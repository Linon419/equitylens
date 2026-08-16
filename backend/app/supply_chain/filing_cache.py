import gzip
import hashlib
import re

from sqlmodel import Session, select

from app.models.company_model import Company
from app.models.research_model import Filing, FilingSection
from app.supply_chain.contracts import GraphArtifactStore
from app.supply_chain.schemas import OfficialSourceDocument

ANNUAL_FORMS = ("10-K", "20-F", "40-F")
MAX_DOCUMENT_CHARS = 500_000


async def build_cached_filing_source(
    session: Session,
    artifact_store: GraphArtifactStore,
    *,
    company: Company,
    max_chars: int,
) -> OfficialSourceDocument | None:
    if company.id is None:
        return None
    filing = session.exec(
        select(Filing)
        .where(
            Filing.company_id == company.id,
            Filing.form.in_(ANNUAL_FORMS),
            Filing.content_hash.is_not(None),
        )
        .order_by(Filing.filed_at.desc())
    ).first()
    if filing is None:
        return None
    sections = list(
        session.exec(
            select(FilingSection)
            .where(FilingSection.filing_id == filing.id)
            .order_by(FilingSection.ordinal)
        ).all()
    )
    body_text = _bounded_section_text(sections, max_chars=max_chars)
    if len(body_text.strip()) < 20:
        return None
    raw = body_text.encode()
    digest = hashlib.sha256(raw).hexdigest()
    compressed = gzip.compress(raw, mtime=0)
    artifact_key = await artifact_store.put(
        object_key=f"filing-cache/sha256/{digest}.txt.gz",
        body=compressed,
        content_type="application/gzip",
        sha256=hashlib.sha256(compressed).hexdigest(),
    )
    compact_accession = re.sub(r"[^0-9]", "", filing.accession_number)
    return OfficialSourceDocument(
        source_id=f"cached-filing:{filing.id}",
        source_key=f"sec:{company.cik}:{filing.form.casefold()}:{compact_accession}",
        source_type="sec_filing",
        publisher="U.S. Securities and Exchange Commission",
        title=f"{company.name} {filing.form} filed {filing.filed_at.isoformat()}",
        canonical_url=filing.source_url,
        published_at=filing.filed_at,
        content_hash=digest,
        artifact_key=artifact_key,
        content_type="text/plain",
        body_text=body_text,
    )


def _bounded_section_text(
    sections: list[FilingSection],
    *,
    max_chars: int,
) -> str:
    if not sections or max_chars < 20:
        return ""
    budget = min(max_chars, MAX_DOCUMENT_CHARS)
    allocation = max(1, budget // len(sections))
    blocks = [
        f"[{section.heading} | {section.source_anchor}]\n{section.text[:allocation]}"
        for section in sections
    ]
    return "\n\n".join(blocks)[:budget]
