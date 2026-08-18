import asyncio
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

from sqlmodel import Session, select

from app.core.errors import DomainError
from app.filings.artifacts import compress_filing
from app.filings.mapper import (
    is_earnings_release_filing,
    latest_10k,
    latest_annual_filing,
    latest_filing_evidence,
)
from app.filings.parser import parse_research_sections
from app.filings.schemas import StoredFiling
from app.models.company_model import Company
from app.models.research_model import Filing, FilingArtifact, FilingSection
from app.providers.sec import FilingContent, FilingReference, SecDataProvider

_MAX_CONCURRENT_FILING_DOWNLOADS = 3


class LatestAnnualFilingPreparer:
    """Resolve and persist the annual filing plus its incremental evidence."""

    def __init__(
        self,
        session: Session,
        provider: SecDataProvider,
        *,
        max_bytes: int = 15 * 1024 * 1024,
    ) -> None:
        self._session = session
        self._provider = provider
        self._max_bytes = max_bytes

    async def prepare_latest(self, *, company_id: int) -> Filing:
        company = self._session.get(Company, company_id)
        if company is None:
            raise DomainError("COMPANY_NOT_FOUND", 404)
        stored = await download_latest_filing_evidence(
            self._session,
            company,
            self._provider,
            max_bytes=self._max_bytes,
        )
        return stored[0].filing


async def download_latest_10k(
    session: Session,
    company: Company,
    provider: SecDataProvider,
    *,
    now: datetime | None = None,
    max_bytes: int = 15 * 1024 * 1024,
) -> StoredFiling:
    current_time = now or datetime.now(UTC)
    submissions = await provider.get_submissions(company.cik)
    reference = latest_10k(company.cik, submissions)
    return await _download_filing(
        session,
        company,
        provider,
        reference=reference,
        now=current_time,
        max_bytes=max_bytes,
    )


async def download_latest_annual_filing(
    session: Session,
    company: Company,
    provider: SecDataProvider,
    *,
    now: datetime | None = None,
    max_bytes: int = 15 * 1024 * 1024,
) -> StoredFiling:
    current_time = now or datetime.now(UTC)
    submissions = await provider.get_submissions(company.cik)
    reference = latest_annual_filing(company.cik, submissions)
    return await _download_filing(
        session,
        company,
        provider,
        reference=reference,
        now=current_time,
        max_bytes=max_bytes,
    )


async def download_latest_filing_evidence(
    session: Session,
    company: Company,
    provider: SecDataProvider,
    *,
    now: datetime | None = None,
    max_bytes: int = 15 * 1024 * 1024,
) -> tuple[StoredFiling, ...]:
    current_time = now or datetime.now(UTC)
    submissions = await provider.get_submissions(company.cik)
    references = latest_filing_evidence(company.cik, submissions)
    earnings_releases = [
        reference for reference in references if is_earnings_release_filing(reference)
    ]
    latest_release = max(
        earnings_releases,
        key=lambda reference: reference.filed_at,
        default=None,
    )
    stored: list[StoredFiling | None] = [None] * len(references)
    pending: list[tuple[int, FilingReference, bool]] = []
    for index, reference in enumerate(references):
        prefer_release = (
            latest_release is not None
            and reference.accession_number == latest_release.accession_number
        )
        existing = _find_filing(session, company, reference.accession_number)
        if existing is not None and not (
            prefer_release
            and existing.primary_document == reference.primary_document
        ):
            cached = _load_complete_filing(session, existing)
            if cached is not None:
                stored[index] = cached
                continue
        pending.append((index, reference, prefer_release))

    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_FILING_DOWNLOADS)
    downloaded = await asyncio.gather(
        *(
            _fetch_filing_content(
                provider,
                reference,
                prefer_earnings_release=prefer_release,
                max_bytes=max_bytes,
                semaphore=semaphore,
            )
            for _, reference, prefer_release in pending
        )
    )
    for (index, reference, prefer_release), content in zip(
        pending,
        downloaded,
        strict=True,
    ):
        stored[index] = await _download_filing(
            session,
            company,
            provider,
            reference=reference,
            now=current_time,
            max_bytes=max_bytes,
            content=content,
            prefer_earnings_release=prefer_release,
        )
    return tuple(item for item in stored if item is not None)


async def _download_filing(
    session: Session,
    company: Company,
    provider: SecDataProvider,
    *,
    reference: FilingReference,
    now: datetime,
    max_bytes: int,
    content: FilingContent | None = None,
    prefer_earnings_release: bool = False,
) -> StoredFiling:
    existing = _find_filing(session, company, reference.accession_number)
    if existing is not None and not (
        prefer_earnings_release
        and existing.primary_document == reference.primary_document
    ):
        stored = _load_complete_filing(session, existing)
        if stored is not None:
            return stored

    if content is None:
        content = await _filing_content(
            provider,
            reference,
            prefer_earnings_release=prefer_earnings_release,
            max_bytes=max_bytes,
        )
    if content is not None and not _is_html(content.content_type, content.body):
        content = None
    content = content or await provider.download_filing(reference)
    _validate_html(content.content_type, content.body)
    compressed = compress_filing(content.body, max_bytes=max_bytes)
    sections = parse_research_sections(content.body, form=reference.form)

    try:
        filing = existing or Filing(
            company_id=company.id,
            accession_number=reference.accession_number,
            form=reference.form,
            fiscal_period=_fiscal_period(reference),
            filed_at=reference.filed_at.date(),
            report_date=date.fromisoformat(reference.report_date),
            primary_document=_document_name(content.source_url)
            or reference.primary_document,
            source_url=content.source_url,
            retrieved_at=now,
        )
        filing.content_hash = compressed.sha256
        filing.retrieved_at = now
        filing.primary_document = (
            _document_name(content.source_url) or reference.primary_document
        )
        filing.source_url = content.source_url
        session.add(filing)
        session.flush()

        artifact = session.get(FilingArtifact, filing.id)
        if artifact is None:
            artifact = FilingArtifact(
                filing_id=filing.id,
                content_type=content.content_type,
                compressed_body=compressed.compressed_body,
                compressed_size=compressed.compressed_size,
                uncompressed_size=compressed.uncompressed_size,
                sha256=compressed.sha256,
            )
        else:
            artifact.content_type = content.content_type
            artifact.compressed_body = compressed.compressed_body
            artifact.compressed_size = compressed.compressed_size
            artifact.uncompressed_size = compressed.uncompressed_size
            artifact.sha256 = compressed.sha256
        session.add(artifact)

        for old_section in _filing_sections(session, filing):
            session.delete(old_section)
        for section in sections:
            session.add(
                FilingSection(
                    filing_id=filing.id,
                    heading=section.heading,
                    source_anchor=section.source_anchor,
                    ordinal=section.ordinal,
                    text=section.text,
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        raise

    session.refresh(filing)
    stored_artifact = session.get(FilingArtifact, filing.id)
    if stored_artifact is None:
        raise DomainError("FILING_ARTIFACT_MISSING", 500)
    return StoredFiling(
        filing=filing,
        artifact=stored_artifact,
        sections=tuple(_filing_sections(session, filing)),
    )


def _find_filing(
    session: Session,
    company: Company,
    accession_number: str,
) -> Filing | None:
    return session.exec(
        select(Filing).where(
            Filing.company_id == company.id,
            Filing.accession_number == accession_number,
        )
    ).first()


def _load_complete_filing(
    session: Session,
    filing: Filing,
) -> StoredFiling | None:
    artifact = session.get(FilingArtifact, filing.id)
    if (
        artifact is None
        or filing.content_hash is None
        or artifact.sha256 != filing.content_hash
    ):
        return None
    return StoredFiling(
        filing=filing,
        artifact=artifact,
        sections=tuple(_filing_sections(session, filing)),
    )


def _filing_sections(
    session: Session,
    filing: Filing,
) -> list[FilingSection]:
    return list(
        session.exec(
            select(FilingSection)
            .where(FilingSection.filing_id == filing.id)
            .order_by(FilingSection.ordinal)
        ).all()
    )


def _validate_html(content_type: str, body: bytes) -> None:
    if not _is_html(content_type, body):
        raise DomainError("FILING_CONTENT_INVALID", 415)


def _is_html(content_type: str, body: bytes) -> bool:
    signature = body.lstrip()[:32].lower()
    content_type_is_html = "html" in content_type.lower()
    body_is_html = signature.startswith((b"<!doctype html", b"<html"))
    return content_type_is_html or body_is_html


async def _filing_content(
    provider: SecDataProvider,
    reference: FilingReference,
    *,
    prefer_earnings_release: bool,
    max_bytes: int,
) -> FilingContent | None:
    if not prefer_earnings_release:
        return None
    downloader = getattr(provider, "download_earnings_release", None)
    if downloader is None:
        return None
    try:
        return await downloader(reference, max_bytes=max_bytes)
    except DomainError:
        return None


async def _fetch_filing_content(
    provider: SecDataProvider,
    reference: FilingReference,
    *,
    prefer_earnings_release: bool,
    max_bytes: int,
    semaphore: asyncio.Semaphore,
) -> FilingContent:
    async with semaphore:
        content = await _filing_content(
            provider,
            reference,
            prefer_earnings_release=prefer_earnings_release,
            max_bytes=max_bytes,
        )
        if content is not None and not _is_html(content.content_type, content.body):
            content = None
        return content or await provider.download_filing(reference)


def _fiscal_period(reference: FilingReference) -> str | None:
    year = reference.report_date[:4]
    if reference.form in {"10-K", "20-F"}:
        return f"FY{year}"
    if reference.form == "10-Q":
        return f"Quarter ended {reference.report_date}"
    return None


def _document_name(source_url: str) -> str:
    return urlsplit(source_url).path.rsplit("/", 1)[-1][:255]
