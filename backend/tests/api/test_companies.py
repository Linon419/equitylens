from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, select

from app.models.company_model import Company
from app.models.job_model import IngestionJob
from app.models.research_model import (
    CompanyIntelligenceSnapshot,
    Filing,
    FilingSection,
)
from app.models.supply_chain_model import SupplyChainGraphSnapshot
from app.quota.identity import sign_guest_assertion
from app.supply_chain.reverse_evidence import ConcentrationDisclosure
from app.supply_chain.reverse_verification import ReverseVerificationResult

GRAPH_GUEST = "33333333-3333-4333-8333-333333333333"


def graph_headers(guest_id: str = GRAPH_GUEST) -> dict[str, str]:
    return {
        "x-guest-assertion": sign_guest_assertion(
            guest_id=guest_id,
            ip_hash="c" * 64,
            secret="g" * 32,
            now=datetime.now(UTC),
        )
    }


def test_company_search_and_identity_are_public(phase_2_api) -> None:
    search = phase_2_api.client.get("/api/v1/companies/search?q=apple")
    assert search.status_code == 200
    assert search.json() == {
        "items": [{"symbol": "AAPL", "name": "Apple Inc.", "exchange": "NMS"}],
        "count": 1,
    }

    company = phase_2_api.client.get("/api/v1/companies/aapl")
    assert company.status_code == 200
    assert company.json()["cik"] == "0000320193"
    assert company.json()["symbol"] == "AAPL"
    assert company.json()["sector"] == "Technology"
    assert company.json()["industry"] == "Consumer Electronics"


def test_company_market_returns_compact_valuation_context(phase_2_api) -> None:
    response = phase_2_api.client.get("/api/v1/companies/AAPL/market")

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "AAPL"
    assert payload["price"] == {"value": "212.48000000", "missing_reason": None}
    assert payload["trailing_eps"]["value"] == "6.42000000"
    assert payload["trailing_pe"]["value"] == "33.09657300"
    assert payload["forward_pe"]["value"] == "29.40000000"
    assert payload["provider"] == "yahoo"
    assert payload["freshness"] == "fresh"


def test_company_financials_return_four_years_and_ttm(phase_2_api) -> None:
    response = phase_2_api.client.get("/api/v1/companies/AAPL/financials")

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "AAPL"
    assert payload["source"] == "SEC XBRL Company Facts"
    revenue = next(
        item for item in payload["series"] if item["metric_key"] == "revenue"
    )
    assert [point["period_key"] for point in revenue["annual"]] == [
        "FY2022",
        "FY2023",
        "FY2024",
        "FY2025",
    ]
    assert revenue["ttm"]["value"] == "401000000000.0000"


@pytest.mark.parametrize("filing_form", ["10-K", "20-F"])
def test_company_intelligence_returns_localized_verified_citations(
    phase_2_api,
    filing_form: str,
) -> None:
    phase_2_api.client.get("/api/v1/companies/AAPL")
    with Session(phase_2_api.engine) as session:
        company = session.exec(
            select(Company).where(Company.symbol == "AAPL")
        ).one()
        filing = Filing(
            company_id=company.id,
            accession_number="0000320193-25-000079",
            form=filing_form,
            fiscal_period="FY2025",
            filed_at=date(2025, 10, 31),
            report_date=date(2025, 9, 27),
            primary_document="aapl-20250927.htm",
            source_url="https://www.sec.gov/example/aapl-20250927.htm",
        )
        session.add(filing)
        session.commit()
        session.refresh(filing)
        section = FilingSection(
            filing_id=filing.id,
            heading="Item 1. Business",
            source_anchor="item-1-business",
            ordinal=0,
            text="The Company designs and sells products and services.",
        )
        session.add(section)
        session.commit()
        session.refresh(section)
        base = {
            "core_businesses": [
                {
                    "claim_id": "business-1",
                    "title": "Devices and services",
                    "explanation": "Products anchor a services ecosystem.",
                    "confidence": "High",
                    "citation_ids": ["citation-1"],
                }
            ],
            "revenue_engines": [],
            "upstream": [],
            "company_layer": [],
            "downstream": [],
            "competitors": [],
            "material_dependencies": [],
            "citations": [
                {
                    "citation_id": "citation-1",
                    "section_id": str(section.id),
                    "excerpt": "The Company designs and sells products and services.",
                }
            ],
            "evidence_coverage": "complete",
            "overall_confidence": "High",
        }
        snapshot = CompanyIntelligenceSnapshot(
            company_id=company.id,
            filing_id=filing.id,
            status="completed",
            evidence_coverage="complete",
            schema_version="v1",
            prompt_version="p1",
            model_id="model-1",
            content_en={**base, "locale": "en"},
            content_zh={**base, "locale": "zh"},
            overall_confidence="High",
        )
        session.add(snapshot)
        session.commit()

    response = phase_2_api.client.get(
        "/api/v1/companies/AAPL/intelligence?locale=en"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["content"]["core_businesses"][0]["claim_id"] == "business-1"
    assert payload["filing_type"] == filing_form
    assert payload["citations"][0]["filing_type"] == filing_form
    assert payload["citations"][0]["source_url"].endswith("#item-1-business")


def test_company_search_rejects_blank_queries_with_request_id(phase_2_api) -> None:
    response = phase_2_api.client.get(
        "/api/v1/companies/search?q=%20",
        headers={"x-request-id": "company-test-request"},
    )

    assert response.status_code == 422
    assert response.json() == {
        "code": "COMPANY_SEARCH_QUERY_INVALID",
        "request_id": "company-test-request",
    }


def test_company_identity_returns_stable_not_found(phase_2_api) -> None:
    response = phase_2_api.client.get("/api/v1/companies/NVDA")

    assert response.status_code == 404
    assert response.json()["code"] == "COMPANY_NOT_FOUND"


def test_supply_chain_graph_defaults_to_verified_english(phase_2_api) -> None:
    response = phase_2_api.client.get(
        "/api/v1/companies/AAPL/supply-chain-graph",
        headers=graph_headers(),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["snapshot"]["symbol"] == "AAPL"
    assert payload["snapshot"]["thesis"] == "Apple supply chain"
    assert payload["quota"]["limit"] == 2
    assert phase_2_api.graphs.calls[-1]["evidence"] == {"verified"}
    assert phase_2_api.graphs.calls[-1]["limit"] == 40


def test_supply_chain_graph_supports_chinese_and_potential_edges(
    phase_2_api,
) -> None:
    response = phase_2_api.client.get(
        "/api/v1/companies/AAPL/supply-chain-graph"
        "?locale=zh&evidence=verified,potential&limit=10",
        headers=graph_headers(),
    )

    assert response.status_code == 200
    assert response.json()["nodes"][0]["label"] == "苹果"
    assert phase_2_api.graphs.calls[-1]["evidence"] == {
        "verified",
        "potential",
    }
    assert phase_2_api.graphs.calls[-1]["limit"] == 10


def test_supply_chain_graph_rejects_invalid_filters(phase_2_api) -> None:
    for query in ("evidence=potential", "locale=fr", "limit=99"):
        response = phase_2_api.client.get(
            f"/api/v1/companies/AAPL/supply-chain-graph?{query}",
            headers=graph_headers(),
        )
        assert response.status_code == 422


def test_supply_chain_graph_returns_stable_missing_error(phase_2_api) -> None:
    phase_2_api.graphs.missing = True

    response = phase_2_api.client.get(
        "/api/v1/companies/AAPL/supply-chain-graph",
        headers=graph_headers(),
    )

    assert response.status_code == 404
    assert response.json()["code"] == "GRAPH_NOT_FOUND"


def test_supply_chain_graph_sync_accepts_graph_job(phase_2_api) -> None:
    response = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": True},
        headers=graph_headers(),
    )

    assert response.status_code == 202
    payload = response.json()
    assert payload["status"] == "accepted"
    assert payload["job"]["result_kind"] == "supply_chain_graph"
    assert payload["job"]["graph_snapshot_id"] is None
    assert payload["quota"]["used"] == 1

    duplicate = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=graph_headers(),
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["status"] == "active_job"


def test_supply_chain_graph_sync_accepts_foreign_issuer_annual_filing(
    phase_2_api,
) -> None:
    response = phase_2_api.client.post(
        "/api/v1/companies/BABA/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=graph_headers(),
    )

    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    assert response.json()["job"]["result_kind"] == "supply_chain_graph"


def test_supply_chain_graph_sync_reuses_completed_cached_snapshot(
    phase_2_api,
) -> None:
    headers = graph_headers()
    accepted = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=headers,
    )
    job_id = UUID(accepted.json()["job"]["id"])
    with Session(phase_2_api.engine) as session:
        job = session.get(IngestionJob, job_id)
        assert job is not None
        snapshot = SupplyChainGraphSnapshot(
            company_id=job.company_id,
            status="completed",
            schema_version="supply-chain-graph.v1",
            prompt_version="supply-chain-graph.2026-07-14",
            model_id="gpt-5-mini",
            source_fingerprint="d" * 64,
            content_en={"focus_node_key": "company:0000320193"},
            content_zh={"focus_node_key": "company:0000320193"},
            evidence_coverage="complete",
            node_count=1,
            edge_count=0,
            generated_at=datetime.now(UTC),
            verified_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        session.add(snapshot)
        session.flush()
        job.state = "completed"
        job.current_step = "completed"
        job.graph_snapshot_id = snapshot.id
        snapshot_id = snapshot.id
        session.add(job)
        session.commit()

    reused = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=headers,
    )

    assert reused.status_code == 200
    assert reused.json()["status"] == "reused_snapshot"
    assert reused.json()["snapshot_id"] == str(snapshot_id)


def test_supply_chain_graph_sync_shares_active_job_across_guests(
    phase_2_api,
) -> None:
    first = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=graph_headers("44444444-4444-4444-8444-444444444444"),
    )
    second = phase_2_api.client.post(
        "/api/v1/companies/AAPL/supply-chain-graph/sync",
        json={"force_refresh": False},
        headers=graph_headers("55555555-5555-4555-8555-555555555555"),
    )

    assert first.status_code == second.status_code == 202
    assert second.json()["status"] == "active_job"
    assert second.json()["job"]["id"] == first.json()["job"]["id"]
    assert second.json()["quota"]["used"] == 0


def seed_public_graph(phase_2_api) -> UUID:
    """Persist a minimal published snapshot so latest_public() resolves."""
    phase_2_api.client.get("/api/v1/companies/AAPL")
    with Session(phase_2_api.engine) as session:
        company = session.exec(select(Company).where(Company.symbol == "AAPL")).one()
        snapshot = SupplyChainGraphSnapshot(
            company_id=company.id,
            status="completed",
            schema_version="supply-chain-graph.v1",
            prompt_version="supply-chain-graph.2026-07-14",
            model_id="gpt-5-mini",
            source_fingerprint="e" * 64,
            content_en={},
            content_zh={},
            evidence_coverage="complete",
            generated_at=datetime.now(UTC),
            verified_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        session.add(snapshot)
        session.commit()
        session.refresh(snapshot)
        return snapshot.id


def test_reverse_verify_upgrades_edge_and_returns_disclosure(phase_2_api) -> None:
    snapshot_id = seed_public_graph(phase_2_api)
    edge_id = uuid4()
    phase_2_api.verifier.result = ReverseVerificationResult(
        status="upgraded",
        edge_id=edge_id,
        seller_symbol="TSM",
        disclosure=ConcentrationDisclosure(
            excerpt="Sales to Apple Inc. represented 24% of net revenue.",
            heading="Item 3.D Risk Factors",
            source_anchor="item-3d",
            percent=Decimal("24"),
            named_buyer=True,
        ),
    )

    response = phase_2_api.client.post(
        f"/api/v1/companies/AAPL/supply-chain-graph/edges/{edge_id}/reverse-verify",
        headers=graph_headers(),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "upgraded"
    assert payload["seller_symbol"] == "TSM"
    assert payload["disclosed_percent"] == "24"
    assert "Apple Inc." in payload["excerpt"]
    assert phase_2_api.verifier.calls[-1]["snapshot_id"] == snapshot_id
    assert phase_2_api.verifier.calls[-1]["edge_id"] == edge_id


def test_reverse_verify_reports_absent_disclosure_without_evidence(
    phase_2_api,
) -> None:
    seed_public_graph(phase_2_api)
    edge_id = uuid4()
    phase_2_api.verifier.result = ReverseVerificationResult(
        status="no_disclosure",
        edge_id=edge_id,
        seller_symbol="TSM",
    )

    response = phase_2_api.client.post(
        f"/api/v1/companies/AAPL/supply-chain-graph/edges/{edge_id}/reverse-verify",
        headers=graph_headers(),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "no_disclosure"
    assert payload["excerpt"] is None
    assert payload["source_url"] is None


def test_reverse_verify_requires_a_published_graph(phase_2_api) -> None:
    phase_2_api.client.get("/api/v1/companies/AAPL")

    response = phase_2_api.client.post(
        f"/api/v1/companies/AAPL/supply-chain-graph/edges/{uuid4()}/reverse-verify",
        headers=graph_headers(),
    )

    assert response.status_code == 404
    assert response.json()["code"] == "GRAPH_NOT_FOUND"


def test_reverse_verify_maps_unknown_edge_to_not_found(phase_2_api) -> None:
    seed_public_graph(phase_2_api)
    phase_2_api.verifier.error = LookupError("SUPPLY_CHAIN_EDGE_NOT_FOUND")

    response = phase_2_api.client.post(
        f"/api/v1/companies/AAPL/supply-chain-graph/edges/{uuid4()}/reverse-verify",
        headers=graph_headers(),
    )

    assert response.status_code == 404
    assert response.json()["code"] == "SUPPLY_CHAIN_EDGE_NOT_FOUND"


def test_reverse_verify_does_not_consume_agent_quota(phase_2_api) -> None:
    seed_public_graph(phase_2_api)
    before = phase_2_api.client.get(
        "/api/v1/companies/AAPL/supply-chain-graph", headers=graph_headers()
    ).json()["quota"]

    phase_2_api.client.post(
        f"/api/v1/companies/AAPL/supply-chain-graph/edges/{uuid4()}/reverse-verify",
        headers=graph_headers(),
    )
    after = phase_2_api.client.get(
        "/api/v1/companies/AAPL/supply-chain-graph", headers=graph_headers()
    ).json()["quota"]

    assert before == after
