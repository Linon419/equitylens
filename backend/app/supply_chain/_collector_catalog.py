import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from app.providers.sec import FilingReference
from app.supply_chain.schemas import (
    CompanyIdentity,
    OfficialSourceDocument,
    OfficialSourceMetadata,
    SourceType,
)
from app.supply_chain.source_policy import SourcePolicyError, SourceUrlPolicy

MAX_DISCOVERY_ANCHORS = 512


def build_catalog(
    *,
    company: CompanyIdentity,
    submissions: dict[str, Any],
    policy: SourceUrlPolicy,
    limit: int,
) -> tuple[
    list[OfficialSourceMetadata],
    dict[str, FilingReference],
    tuple[str, ...],
]:
    candidates: list[OfficialSourceMetadata] = []
    filings: dict[str, FilingReference] = {}
    discovery_ids: list[str] = []
    recent = submissions.get("filings", {}).get("recent", {})
    if isinstance(recent, dict):
        columns = (
            recent.get("accessionNumber", []),
            recent.get("filingDate", []),
            recent.get("reportDate", []),
            recent.get("form", []),
            recent.get("primaryDocument", []),
        )
        for accession, filing_date, report_date, form, primary_document in zip(
            *columns,
            strict=False,
        ):
            candidate = filing_candidate(
                company=company,
                accession=str(accession),
                filing_date=str(filing_date),
                report_date=str(report_date),
                form=str(form),
                primary_document=str(primary_document),
            )
            if candidate is not None:
                metadata, filing = candidate
                candidates.append(metadata)
                filings[metadata.source_id] = filing
    issuer_values = (
        (submissions.get("website"), "Official website", False),
        (
            submissions.get("investorWebsite"),
            "Investor relations",
            True,
        ),
    )
    for url, title, discover in issuer_values:
        if not isinstance(url, str) or not url:
            continue
        try:
            canonical_url = policy.validate_url(url).normalized_url
        except SourcePolicyError:
            continue
        url_hash = hashlib.sha256(canonical_url.encode()).hexdigest()[:20]
        metadata = OfficialSourceMetadata(
            source_id=f"issuer:{url_hash}",
            source_key=f"issuer:{company.cik}:{url_hash}",
            source_type="ir_page",
            publisher=company.legal_name,
            title=f"{company.legal_name} {title}",
            canonical_url=canonical_url,
            published_at=None,
        )
        candidates.append(metadata)
        if discover:
            discovery_ids.append(metadata.source_id)
    unique: dict[str, OfficialSourceMetadata] = {}
    for candidate in candidates:
        unique.setdefault(candidate.canonical_url, candidate)
    selected = select_catalog_sources(
        tuple(unique.values()),
        limit=limit,
        discovery_ids=tuple(discovery_ids),
    )
    return (
        selected,
        {
            source.source_id: filings[source.source_id]
            for source in selected
            if source.source_id in filings
        },
        tuple(
            source_id
            for source_id in discovery_ids
            if any(source.source_id == source_id for source in selected)
        ),
    )


def merge_preloaded_documents(
    catalog: list[OfficialSourceMetadata],
    filings: dict[str, FilingReference],
    discovery_ids: tuple[str, ...],
    documents: Sequence[OfficialSourceDocument],
    *,
    limit: int,
) -> tuple[
    list[OfficialSourceMetadata],
    dict[str, FilingReference],
    tuple[str, ...],
    tuple[OfficialSourceDocument, ...],
]:
    if not documents:
        return catalog, filings, discovery_ids, ()
    preloaded_by_url = {document.canonical_url: document for document in documents}
    metadata = [
        OfficialSourceMetadata(
            **document.model_dump(include=set(OfficialSourceMetadata.model_fields))
        )
        for document in documents
    ]
    merged = [
        *metadata,
        *(source for source in catalog if source.canonical_url not in preloaded_by_url),
    ]
    selected = select_catalog_sources(
        tuple(merged),
        limit=limit,
        discovery_ids=discovery_ids,
        protected_ids=frozenset(source.source_id for source in metadata),
    )
    selected_ids = {source.source_id for source in selected}
    return (
        selected,
        {
            source_id: filing
            for source_id, filing in filings.items()
            if source_id in selected_ids
        },
        tuple(source_id for source_id in discovery_ids if source_id in selected_ids),
        tuple(document for document in documents if document.source_id in selected_ids),
    )


def discover_issuer_links(
    body: bytes,
    *,
    index: OfficialSourceDocument,
    company: CompanyIdentity,
    policy: SourceUrlPolicy,
    limit: int,
) -> list[OfficialSourceMetadata]:
    soup = BeautifulSoup(body, "html.parser")
    discovered: dict[str, OfficialSourceMetadata] = {}
    for anchor in soup.find_all("a", href=True, limit=MAX_DISCOVERY_ANCHORS):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        try:
            target = policy.validate_url(
                urljoin(index.canonical_url, href)
            ).normalized_url
        except SourcePolicyError:
            continue
        if target == index.canonical_url:
            continue
        title = " ".join(anchor.get_text(" ", strip=True).split())
        source_type = classify_issuer_link(target, title)
        if source_type is None:
            continue
        digest = hashlib.sha256(target.encode()).hexdigest()[:20]
        fallback_title = urlsplit(target).path.rstrip("/").rsplit("/", 1)[-1]
        metadata = OfficialSourceMetadata(
            source_id=f"issuer-doc:{digest}",
            source_key=f"issuer:{company.cik}:{digest}",
            source_type=source_type,
            publisher=company.legal_name,
            title=(title or fallback_title or "Official document")[:500],
            canonical_url=target,
            published_at=None,
        )
        discovered.setdefault(target, metadata)
        if len(discovered) >= limit:
            break
    return sorted(discovered.values(), key=lambda source: source.source_id)


def select_catalog_sources(
    sources: Sequence[OfficialSourceMetadata],
    *,
    limit: int,
    discovery_ids: tuple[str, ...],
    protected_ids: frozenset[str] = frozenset(),
) -> list[OfficialSourceMetadata]:
    protected = [source for source in sources if source.source_id in protected_ids]
    unprotected = [
        source for source in sources if source.source_id not in protected_ids
    ]
    budget = max(0, limit - len(protected))
    if budget <= 0:
        return protected
    sec_sources = sorted(
        (source for source in unprotected if source.source_type == "sec_filing"),
        key=lambda source: (
            -(source.published_at.toordinal() if source.published_at else 0),
            source.source_id,
        ),
    )
    issuer_sources = sorted(
        (source for source in unprotected if source.source_type != "sec_filing"),
        key=lambda source: (
            source.source_id not in discovery_ids,
            source.source_type,
            source.source_id,
        ),
    )
    issuer_limit = min(len(issuer_sources), max(1, budget // 2))
    if sec_sources:
        issuer_limit = min(issuer_limit, max(0, budget - 1))
    selected = [
        *protected,
        *issuer_sources[:issuer_limit],
        *sec_sources[: max(0, budget - issuer_limit)],
    ]
    if len(selected) < limit:
        remaining = limit - len(selected)
        selected.extend(issuer_sources[issuer_limit : issuer_limit + remaining])
    return selected


def classify_issuer_link(url: str, title: str) -> SourceType | None:
    haystack = f"{url} {title}".casefold()
    if urlsplit(url).path.casefold().endswith(".pdf") or "annual report" in haystack:
        return "annual_report"
    if any(marker in haystack for marker in ("newsroom", "press", "release", "news/")):
        return "official_press_release"
    if any(
        marker in haystack
        for marker in (
            "investor",
            "financial-results",
            "earnings",
            "supplier",
            "supply-chain",
            "manufacturing",
        )
    ):
        return "ir_page"
    return None


def filing_candidate(
    *,
    company: CompanyIdentity,
    accession: str,
    filing_date: str,
    report_date: str,
    form: str,
    primary_document: str,
) -> tuple[OfficialSourceMetadata, FilingReference] | None:
    compact_accession = re.sub(r"[^0-9]", "", accession)
    if not compact_accession or not primary_document or "/" in primary_document:
        return None
    try:
        published_at = date.fromisoformat(filing_date)
    except ValueError:
        return None
    cik_number = str(int(company.cik))
    url = (
        "https://www.sec.gov/Archives/edgar/data/"
        f"{cik_number}/{compact_accession}/{primary_document}"
    )
    normalized_form = form.strip().upper() or "FILING"
    metadata = OfficialSourceMetadata(
        source_id=f"sec:{compact_accession}:{primary_document}",
        source_key=f"sec:{company.cik}:{normalized_form.casefold()}:{compact_accession}",
        source_type="sec_filing",
        publisher="U.S. Securities and Exchange Commission",
        title=f"{company.legal_name} {normalized_form} filed {filing_date}",
        canonical_url=url,
        published_at=published_at,
    )
    return metadata, FilingReference(
        accession_number=accession,
        form=normalized_form,
        filed_at=datetime.combine(published_at, datetime.min.time(), tzinfo=UTC),
        report_date=report_date,
        primary_document=primary_document,
        source_url=url,
    )
