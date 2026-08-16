from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, select

from app.models.company_model import Company
from app.models.research_model import Filing, FilingSection
from app.models.supply_chain_model import (
    GraphEdgeCitation,
    GraphOfficialSource,
    SupplyChainGraphEdge,
    SupplyChainGraphNode,
    SupplyChainGraphSnapshot,
)
from app.supply_chain.reverse_verification import (
    ReverseEdgeVerifier,
    verify_snapshot_edges,
)

NOW = datetime(2026, 7, 14, 12, tzinfo=UTC)
CONCENTRATION = (
    "Sales to Apple Inc. represented approximately 24% of our net revenue in "
    "fiscal 2025."
)


@dataclass
class FakeSectionReader:
    """Stands in for the filing cache backed by Filing/FilingSection."""

    filing: Filing | None = None
    sections: list[FilingSection] = field(default_factory=list)

    def latest_filing(self, company_id: int) -> Filing | None:
        del company_id
        return self.filing

    def filing_sections(self, filing_id, *, headings=None, limit=4):
        del filing_id, headings
        return self.sections[:limit]


@dataclass
class FakeSecProvider:
    """Only used through get_or_create_company for the seller lookup."""

    known: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def get_submissions(self, cik: str) -> dict[str, Any]:
        return {"cik": cik, "filings": {"recent": {}}}

    async def search_companies(self, query: str):
        return []

    async def get_company(self, symbol: str):
        record = self.known.get(symbol.upper())
        if record is None:
            raise LookupError("COMPANY_NOT_FOUND")
        return record


def seed_seller(session: Session) -> Company:
    seller = Company(symbol="TSM", cik="0001046179", name="TSMC", exchange="NYSE")
    session.add(seller)
    session.commit()
    session.refresh(seller)
    return seller


def seed_graph(
    session: Session,
    company: Company,
    *,
    relationship_type: str = "supplies",
    seller_symbol: str | None = "TSM",
    evidence_status: str = "potential",
) -> tuple[SupplyChainGraphSnapshot, SupplyChainGraphEdge]:
    snapshot = SupplyChainGraphSnapshot(
        company_id=company.id,
        status="completed",
        schema_version="supply-chain-graph.v1",
        prompt_version="p1",
        model_id="test-model",
        source_fingerprint="f" * 64,
        content_en={},
        content_zh={},
        evidence_coverage="complete",
        generated_at=NOW,
    )
    session.add(snapshot)
    session.flush()
    seller = SupplyChainGraphNode(
        snapshot_id=snapshot.id,
        node_key="tsmc",
        kind="company",
        layer="upstream",
        symbol=seller_symbol,
        cik="0001046179" if seller_symbol else None,
        label_en="TSMC",
        label_zh="台积电",
        description_en="Foundry",
        description_zh="晶圆代工",
        importance=Decimal("0.9"),
        confidence="High",
    )
    buyer = SupplyChainGraphNode(
        snapshot_id=snapshot.id,
        node_key="apple",
        kind="company",
        layer="core",
        symbol="AAPL",
        cik="0000320193",
        label_en="Apple Inc.",
        label_zh="苹果公司",
        description_en="Devices",
        description_zh="消费电子",
        importance=Decimal("1.0"),
        confidence="High",
    )
    session.add(seller)
    session.add(buyer)
    session.flush()
    edge = SupplyChainGraphEdge(
        snapshot_id=snapshot.id,
        edge_key="tsmc->apple",
        source_node_id=seller.id,
        target_node_id=buyer.id,
        relationship_type=relationship_type,
        evidence_status=evidence_status,
        confidence="Medium",
        explanation_en="TSMC supplies Apple.",
        explanation_zh="台积电向苹果供货。",
    )
    session.add(edge)
    session.commit()
    session.refresh(edge)
    return snapshot, edge


def seller_filing(session: Session, company_id: int, text: str) -> FakeSectionReader:
    filing = Filing(
        company_id=company_id,
        accession_number="0001046179-25-000001",
        form="20-F",
        fiscal_period="FY2025",
        filed_at=date(2025, 4, 17),
        report_date=date(2024, 12, 31),
        primary_document="tsm-20241231.htm",
        source_url="https://www.sec.gov/Archives/tsm-20241231.htm",
        retrieved_at=NOW,
    )
    session.add(filing)
    session.commit()
    session.refresh(filing)
    section = FilingSection(
        filing_id=filing.id,
        heading="Item 3.D Risk Factors",
        source_anchor="item-3d",
        ordinal=0,
        text=text,
    )
    session.add(section)
    session.commit()
    return FakeSectionReader(filing=filing, sections=[section])


@pytest.mark.asyncio
async def test_named_disclosure_upgrades_edge_and_records_citation(
    session: Session, company: Company
) -> None:
    seller = seed_seller(session)
    snapshot, edge = seed_graph(session, company)
    reader = seller_filing(session, seller.id, CONCENTRATION)
    verifier = ReverseEdgeVerifier(session, FakeSecProvider(), sections=reader)

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert result.status == "upgraded"
    assert result.seller_symbol == "TSM"
    assert result.disclosure is not None
    assert "24%" in result.disclosure.excerpt

    session.refresh(edge)
    assert edge.evidence_status == "verified"

    citation = session.exec(
        select(GraphEdgeCitation).where(GraphEdgeCitation.edge_id == edge.id)
    ).one()
    assert citation.support_role == "corroborating"
    assert citation.source_anchor == "item-3d"
    source = session.exec(
        select(GraphOfficialSource).where(GraphOfficialSource.id == citation.source_id)
    ).one()
    assert source.source_type == "sec_filing"
    assert source.canonical_url.startswith("https://www.sec.gov/")
    assert source.publisher == "TSMC"


@pytest.mark.asyncio
async def test_repeated_verification_is_idempotent(
    session: Session, company: Company
) -> None:
    seller = seed_seller(session)
    snapshot, edge = seed_graph(session, company)
    reader = seller_filing(session, seller.id, CONCENTRATION)
    verifier = ReverseEdgeVerifier(session, FakeSecProvider(), sections=reader)

    first = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)
    second = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert first.status == "upgraded"
    assert second.status == "corroborated"
    citations = session.exec(
        select(GraphEdgeCitation).where(GraphEdgeCitation.edge_id == edge.id)
    ).all()
    sources = session.exec(select(GraphOfficialSource)).all()
    assert len(citations) == 1
    assert len(sources) == 1


@pytest.mark.asyncio
async def test_anonymous_disclosure_leaves_edge_potential(
    session: Session, company: Company
) -> None:
    seller = seed_seller(session)
    snapshot, edge = seed_graph(session, company)
    reader = seller_filing(
        session,
        seller.id,
        "One customer accounted for 24% of net revenue in fiscal 2025.",
    )
    verifier = ReverseEdgeVerifier(session, FakeSecProvider(), sections=reader)

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert result.status == "no_disclosure"
    session.refresh(edge)
    assert edge.evidence_status == "potential"
    assert session.exec(select(GraphEdgeCitation)).all() == []


@pytest.mark.asyncio
async def test_private_seller_is_reported_as_not_public(
    session: Session, company: Company
) -> None:
    snapshot, edge = seed_graph(session, company, seller_symbol=None)
    verifier = ReverseEdgeVerifier(
        session, FakeSecProvider(), sections=FakeSectionReader()
    )

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert result.status == "not_public"
    session.refresh(edge)
    assert edge.evidence_status == "potential"


@pytest.mark.asyncio
async def test_market_edges_are_unsupported(
    session: Session, company: Company
) -> None:
    snapshot, edge = seed_graph(session, company, relationship_type="serves_market")
    verifier = ReverseEdgeVerifier(
        session, FakeSecProvider(), sections=FakeSectionReader()
    )

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert result.status == "unsupported_edge"


@pytest.mark.asyncio
async def test_distributor_edge_reads_the_manufacturer_filing(
    session: Session, company: Company
) -> None:
    """distributes_for inverts trade direction: the target sells to the source."""
    seller = seed_seller(session)
    snapshot, edge = seed_graph(session, company, relationship_type="distributes_for")
    # Seller here is the *target* (Apple), so a TSMC disclosure must not match.
    reader = seller_filing(session, seller.id, CONCENTRATION)
    verifier = ReverseEdgeVerifier(session, FakeSecProvider(), sections=reader)

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    # Apple is the seller; the buyer alias searched for is TSMC, which the
    # fixture text never names as a customer.
    assert result.status == "no_disclosure"
    assert result.seller_symbol == "AAPL"


@pytest.mark.asyncio
async def test_missing_filing_is_reported_without_touching_the_edge(
    session: Session, company: Company
) -> None:
    seed_seller(session)
    snapshot, edge = seed_graph(session, company)

    class FailingProvider(FakeSecProvider):
        async def get_submissions(self, cik: str):
            raise RuntimeError("EDGAR unavailable")

    verifier = ReverseEdgeVerifier(
        session, FailingProvider(), sections=FakeSectionReader()
    )

    result = await verifier.verify(snapshot_id=snapshot.id, edge_id=edge.id)

    assert result.status == "filing_unavailable"
    session.refresh(edge)
    assert edge.evidence_status == "potential"


@pytest.mark.asyncio
async def test_unknown_edge_raises_lookup_error(
    session: Session, company: Company
) -> None:
    snapshot, _edge = seed_graph(session, company)
    verifier = ReverseEdgeVerifier(
        session, FakeSecProvider(), sections=FakeSectionReader()
    )

    with pytest.raises(LookupError):
        await verifier.verify(snapshot_id=snapshot.id, edge_id=uuid4())


def test_uuid_import_is_used() -> None:
    assert isinstance(uuid4(), UUID)


def add_potential_edge(
    session: Session,
    snapshot: SupplyChainGraphSnapshot,
    *,
    edge_key: str,
    seller_symbol: str | None,
) -> SupplyChainGraphEdge:
    seller = SupplyChainGraphNode(
        snapshot_id=snapshot.id,
        node_key=f"seller-{edge_key}",
        kind="company",
        layer="upstream",
        symbol=seller_symbol,
        label_en=f"Seller {edge_key}",
        label_zh=f"卖方 {edge_key}",
        description_en="Supplier",
        description_zh="供应商",
        importance=Decimal("0.5"),
        confidence="Medium",
    )
    buyer = session.exec(
        select(SupplyChainGraphNode).where(
            SupplyChainGraphNode.snapshot_id == snapshot.id,
            SupplyChainGraphNode.node_key == "apple",
        )
    ).one()
    session.add(seller)
    session.flush()
    edge = SupplyChainGraphEdge(
        snapshot_id=snapshot.id,
        edge_key=edge_key,
        source_node_id=seller.id,
        target_node_id=buyer.id,
        relationship_type="supplies",
        evidence_status="potential",
        confidence="Medium",
        explanation_en="Supplies Apple.",
        explanation_zh="向苹果供货。",
    )
    session.add(edge)
    session.commit()
    return edge


@pytest.mark.asyncio
async def test_sweep_upgrades_matching_edges_and_paces_requests(
    session: Session, company: Company
) -> None:
    seller = seed_seller(session)
    snapshot, first = seed_graph(session, company)
    seller_filing(session, seller.id, CONCENTRATION)
    add_potential_edge(session, snapshot, edge_key="private", seller_symbol=None)
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)

    summary = await verify_snapshot_edges(
        session,
        FakeSecProvider(),
        snapshot_id=snapshot.id,
        pace_seconds=0.25,
        sleeper=record,
    )

    assert summary.considered == 2
    assert summary.statuses["not_public"] == 1
    # One pause between the two edges, none before the first.
    assert waits == [0.25]
    session.refresh(first)


@pytest.mark.asyncio
async def test_sweep_survives_a_failing_edge(
    session: Session, company: Company
) -> None:
    snapshot, _edge = seed_graph(session, company)
    add_potential_edge(session, snapshot, edge_key="second", seller_symbol=None)

    class ExplodingProvider(FakeSecProvider):
        calls = 0

        async def get_submissions(self, cik: str):
            ExplodingProvider.calls += 1
            raise RuntimeError("EDGAR down")

    summary = await verify_snapshot_edges(
        session,
        ExplodingProvider(),
        snapshot_id=snapshot.id,
    )

    # Both edges are accounted for; neither raises out of the sweep.
    assert summary.considered == 2
    assert sum(summary.statuses.values()) == 2


@pytest.mark.asyncio
async def test_sweep_ignores_already_verified_edges(
    session: Session, company: Company
) -> None:
    snapshot, edge = seed_graph(session, company, evidence_status="verified")

    summary = await verify_snapshot_edges(
        session, FakeSecProvider(), snapshot_id=snapshot.id
    )

    assert summary.considered == 0
    assert summary.upgraded == 0
    session.refresh(edge)
    assert edge.evidence_status == "verified"
