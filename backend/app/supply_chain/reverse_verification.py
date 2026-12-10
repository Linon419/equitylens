"""Verify a supply-chain edge against the seller's own annual filing.

The graph's own extraction reads the focus company's disclosures. This service
closes the loop from the other side: it pulls the *seller's* 10-K/20-F and
looks for the customer-concentration statement that names the buyer. A match
promotes the edge from ``potential`` to ``verified`` and attaches the
counterparty quote as a corroborating citation.

Counterparty filings are stored through the normal ``Filing``/``FilingSection``
tables, so the download is shared by every graph that touches the same
supplier — the first company to need TSMC's 20-F pays for it, everyone after
reads from the database.
"""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

from loguru import logger
from sqlmodel import Session, select

from app.chat.context.structured_repository import SqlStructuredContextRepository
from app.companies.service import get_or_create_company
from app.filings.service import download_latest_annual_filing
from app.models.company_model import Company
from app.models.research_model import Filing, FilingSection
from app.models.supply_chain_model import (
    GraphEdgeCitation,
    GraphOfficialSource,
    SupplyChainGraphEdge,
    SupplyChainGraphNode,
)
from app.providers.sec import SecDataProvider
from app.supply_chain.reverse_evidence import (
    ConcentrationDisclosure,
    buyer_aliases,
    extract_customer_concentration,
    trade_direction,
)

ReverseVerificationStatus = Literal[
    "upgraded",
    "corroborated",
    "no_disclosure",
    "not_public",
    "unsupported_edge",
    "filing_unavailable",
]

SECTION_SCAN_LIMIT = 40


@dataclass(frozen=True, slots=True)
class ReverseVerificationResult:
    status: ReverseVerificationStatus
    edge_id: UUID
    seller_symbol: str | None = None
    disclosure: ConcentrationDisclosure | None = None
    citation_id: UUID | None = None


class SectionReader(Protocol):
    def latest_filing(self, company_id: int) -> Filing | None: ...

    def filing_sections(
        self,
        filing_id: UUID,
        *,
        headings: list[str] | None = None,
        limit: int = 4,
    ) -> list[FilingSection]: ...


class ReverseEdgeVerifier:
    def __init__(
        self,
        session: Session,
        sec_provider: SecDataProvider,
        *,
        sections: SectionReader | None = None,
        max_filing_bytes: int = 15 * 1024 * 1024,
    ) -> None:
        self._session = session
        self._sec_provider = sec_provider
        self._sections = sections or SqlStructuredContextRepository(session)
        self._max_filing_bytes = max_filing_bytes

    async def verify(
        self,
        *,
        snapshot_id: UUID,
        edge_id: UUID,
    ) -> ReverseVerificationResult:
        edge = self._edge(snapshot_id, edge_id)
        direction = trade_direction(edge.relationship_type)
        if direction is None:
            return ReverseVerificationResult("unsupported_edge", edge_id)
        seller_role, buyer_role = direction
        seller = self._node(snapshot_id, _endpoint(edge, seller_role))
        buyer = self._node(snapshot_id, _endpoint(edge, buyer_role))
        if seller.symbol is None:
            # Private suppliers file nothing; the edge honestly stays potential.
            return ReverseVerificationResult("not_public", edge_id)

        try:
            company = await get_or_create_company(
                self._session,
                self._sec_provider,
                seller.symbol,
            )
        except Exception:
            logger.warning("Reverse verification: unknown seller {}", seller.symbol)
            return ReverseVerificationResult(
                "not_public", edge_id, seller_symbol=seller.symbol
            )

        sections = await self._seller_sections(company)
        if not sections:
            return ReverseVerificationResult(
                "filing_unavailable", edge_id, seller_symbol=seller.symbol
            )

        disclosure = extract_customer_concentration(
            sections,
            buyer_aliases([buyer.label_en, buyer.label_zh], buyer.symbol),
        )
        if disclosure is None:
            return ReverseVerificationResult(
                "no_disclosure", edge_id, seller_symbol=seller.symbol
            )

        filing = self._sections.latest_filing(company.id)
        citation, created = self._record_evidence(
            snapshot_id=snapshot_id,
            edge=edge,
            company=company,
            filing=filing,
            disclosure=disclosure,
        )
        already_verified = edge.evidence_status == "verified"
        edge.evidence_status = "verified"
        self._session.add(edge)
        self._session.commit()
        status: ReverseVerificationStatus = (
            "corroborated" if already_verified and not created else "upgraded"
        )
        return ReverseVerificationResult(
            status,
            edge_id,
            seller_symbol=seller.symbol,
            disclosure=disclosure,
            citation_id=citation.id,
        )

    async def _seller_sections(self, company: Company) -> list[FilingSection]:
        if company.id is None:
            return []
        filing = self._sections.latest_filing(company.id)
        if filing is None:
            try:
                stored = await download_latest_annual_filing(
                    self._session,
                    company,
                    self._sec_provider,
                    max_bytes=self._max_filing_bytes,
                )
            except Exception:
                logger.warning(
                    "Reverse verification: filing unavailable for {}",
                    company.symbol,
                )
                return []
            self._session.commit()
            return list(stored.sections)
        return self._sections.filing_sections(filing.id, limit=SECTION_SCAN_LIMIT)

    def _record_evidence(
        self,
        *,
        snapshot_id: UUID,
        edge: SupplyChainGraphEdge,
        company: Company,
        filing: Filing | None,
        disclosure: ConcentrationDisclosure,
    ) -> tuple[GraphEdgeCitation, bool]:
        source = self._official_source(
            snapshot_id=snapshot_id,
            company=company,
            filing=filing,
        )
        existing = self._session.exec(
            select(GraphEdgeCitation).where(
                GraphEdgeCitation.snapshot_id == snapshot_id,
                GraphEdgeCitation.edge_id == edge.id,
                GraphEdgeCitation.source_id == source.id,
                GraphEdgeCitation.source_anchor == disclosure.source_anchor,
            )
        ).first()
        if existing is not None:
            return existing, False
        citation = GraphEdgeCitation(
            snapshot_id=snapshot_id,
            edge_id=edge.id,
            source_id=source.id,
            excerpt=disclosure.excerpt,
            source_anchor=disclosure.source_anchor,
            support_role="corroborating",
        )
        self._session.add(citation)
        self._session.flush()
        return citation, True

    def _official_source(
        self,
        *,
        snapshot_id: UUID,
        company: Company,
        filing: Filing | None,
    ) -> GraphOfficialSource:
        url = filing.source_url if filing else f"https://www.sec.gov/cgi-bin/browse-edgar?CIK={company.cik}"
        content_hash = hashlib.sha256(
            f"reverse:{company.cik}:{url}".encode()
        ).hexdigest()
        existing = self._session.exec(
            select(GraphOfficialSource).where(
                GraphOfficialSource.snapshot_id == snapshot_id,
                GraphOfficialSource.content_hash == content_hash,
            )
        ).first()
        if existing is not None:
            return existing
        source = GraphOfficialSource(
            snapshot_id=snapshot_id,
            source_type="sec_filing",
            publisher=company.name,
            title=_source_title(company, filing),
            canonical_url=url,
            published_at=filing.filed_at if filing else None,
            fetched_at=datetime.now(UTC),
            content_hash=content_hash,
            artifact_key=f"filing:{filing.id}" if filing else f"edgar:{company.cik}",
        )
        self._session.add(source)
        self._session.flush()
        return source

    def _edge(self, snapshot_id: UUID, edge_id: UUID) -> SupplyChainGraphEdge:
        edge = self._session.exec(
            select(SupplyChainGraphEdge).where(
                SupplyChainGraphEdge.snapshot_id == snapshot_id,
                SupplyChainGraphEdge.id == edge_id,
            )
        ).first()
        if edge is None:
            raise LookupError("SUPPLY_CHAIN_EDGE_NOT_FOUND")
        return edge

    def _node(self, snapshot_id: UUID, node_id: UUID) -> SupplyChainGraphNode:
        node = self._session.exec(
            select(SupplyChainGraphNode).where(
                SupplyChainGraphNode.snapshot_id == snapshot_id,
                SupplyChainGraphNode.id == node_id,
            )
        ).first()
        if node is None:
            raise LookupError("SUPPLY_CHAIN_NODE_NOT_FOUND")
        return node


def _endpoint(edge: SupplyChainGraphEdge, role: str) -> UUID:
    return edge.source_node_id if role == "source" else edge.target_node_id


def _source_title(company: Company, filing: Filing | None) -> str:
    if filing is None:
        return f"{company.symbol} SEC filings"
    period = filing.fiscal_period or filing.filed_at.year
    return f"{company.symbol} {filing.form} {period} · customer concentration"


@dataclass(frozen=True, slots=True)
class SnapshotVerificationSummary:
    """Aggregate outcome of a background sweep over one snapshot."""

    considered: int
    upgraded: int
    statuses: dict[str, int]


async def verify_snapshot_edges(
    session: Session,
    sec_provider: SecDataProvider,
    *,
    snapshot_id: UUID,
    pace_seconds: float = 0.0,
    sleeper: Callable[[float], Awaitable[None]] | None = None,
    max_edges: int = 60,
) -> SnapshotVerificationSummary:
    """Sweep a published snapshot, corroborating every ``potential`` edge.

    Runs after publication so first-generation latency is untouched. One edge
    failing never aborts the sweep — the graph simply keeps that edge
    ``potential``.
    """
    verifier = ReverseEdgeVerifier(session, sec_provider)
    wait = sleeper or asyncio.sleep
    edges = list(
        session.exec(
            select(SupplyChainGraphEdge)
            .where(
                SupplyChainGraphEdge.snapshot_id == snapshot_id,
                SupplyChainGraphEdge.evidence_status == "potential",
            )
            .order_by(SupplyChainGraphEdge.edge_key)
            .limit(max_edges)
        ).all()
    )
    statuses: dict[str, int] = {}
    upgraded = 0
    for index, edge in enumerate(edges):
        if index and pace_seconds > 0:
            await wait(pace_seconds)
        try:
            result = await verifier.verify(snapshot_id=snapshot_id, edge_id=edge.id)
        except Exception:
            logger.warning("Reverse verification failed for edge {}", edge.edge_key)
            statuses["error"] = statuses.get("error", 0) + 1
            session.rollback()
            continue
        statuses[result.status] = statuses.get(result.status, 0) + 1
        if result.status == "upgraded":
            upgraded += 1
    logger.info(
        "Reverse verification swept {} edges on snapshot {}: {}",
        len(edges),
        snapshot_id,
        statuses,
    )
    return SnapshotVerificationSummary(
        considered=len(edges),
        upgraded=upgraded,
        statuses=statuses,
    )
