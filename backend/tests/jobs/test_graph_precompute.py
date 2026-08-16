from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.jobs._graph_precompute import (
    SYSTEM_GRAPH_REQUESTER_HASH,
    GraphPrecomputeServices,
    precompute_supply_chain_graph,
)
from app.jobs._graph_sync import graph_deduplication_key
from app.jobs.service import (
    GraphSynchronizationServices,
    synchronize_supply_chain_graph,
)
from app.models.job_model import AgentDailyUsage, IngestionJob
from app.models.research_model import Filing
from app.models.supply_chain_model import SupplyChainGraphSnapshot
from app.quota.identity import RequestPrincipal
from app.quota.repository import SQLiteQuotaRepository

NOW = datetime(2026, 7, 15, 10, tzinfo=UTC)
ACCESSION = "0000320193-25-000079"


def add_filing(session, company_id: int) -> Filing:
    filing = Filing(
        company_id=company_id,
        accession_number=ACCESSION,
        form="10-K",
        fiscal_period="FY2025",
        filed_at=date(2025, 10, 31),
        report_date=date(2025, 9, 27),
        primary_document="aapl.htm",
        source_url="https://www.sec.gov/aapl.htm",
    )
    session.add(filing)
    session.commit()
    session.refresh(filing)
    return filing


def precompute_services(job_backend):
    return GraphPrecomputeServices(
        job_backend=job_backend,
        schema_version="graph-v1",
        prompt_version="graph-p6",
        model_id="deepseek-v4-flash",
        now=NOW,
    )


@pytest.mark.asyncio
async def test_system_precompute_is_quota_free_and_at_most_one_job(
    job_session,
    job_company,
    job_backend,
) -> None:
    add_filing(job_session, job_company.id)
    services = precompute_services(job_backend)

    first = await precompute_supply_chain_graph(
        job_session,
        company_id=job_company.id,
        services=services,
    )
    second = await precompute_supply_chain_graph(
        job_session,
        company_id=job_company.id,
        services=services,
    )

    assert first is not None
    assert second is not None and second.id == first.id
    assert first.requested_by_type == "system"
    assert first.requested_by_hash == SYSTEM_GRAPH_REQUESTER_HASH
    assert len(first.requested_by_hash) == 64
    assert first.deduplication_key == graph_deduplication_key(
        job_company.id,
        ACCESSION,
        "graph-v1",
        "graph-p6",
        "deepseek-v4-flash",
    )
    assert job_backend.calls == [str(first.id)]
    assert job_session.exec(select(AgentDailyUsage)).all() == []


@pytest.mark.asyncio
async def test_precompute_reuses_active_force_refresh_job(
    job_session,
    job_company,
    job_backend,
) -> None:
    add_filing(job_session, job_company.id)
    key = graph_deduplication_key(
        job_company.id,
        ACCESSION,
        "graph-v1",
        "graph-p6",
        "deepseek-v4-flash",
    )
    active = IngestionJob(
        job_type="supply_chain_graph",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="g" * 64,
        deduplication_key=f"{key}:refresh:active",
        state="extracting",
        current_step="extracting",
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(active)
    job_session.commit()

    result = await precompute_supply_chain_graph(
        job_session,
        company_id=job_company.id,
        services=precompute_services(job_backend),
    )

    assert result is not None and result.id == active.id
    assert job_backend.calls == []


@pytest.mark.asyncio
async def test_precompute_reuses_completed_force_refresh_snapshot(
    job_session,
    job_company,
    job_backend,
) -> None:
    add_filing(job_session, job_company.id)
    key = graph_deduplication_key(
        job_company.id,
        ACCESSION,
        "graph-v1",
        "graph-p6",
        "deepseek-v4-flash",
    )
    snapshot = SupplyChainGraphSnapshot(
        company_id=job_company.id,
        status="completed",
        schema_version="graph-v1",
        prompt_version="graph-p6",
        model_id="deepseek-v4-flash",
        source_fingerprint="f" * 64,
        content_en={"enrichment_status": "complete"},
        content_zh={"enrichment_status": "complete"},
        completed_at=NOW,
    )
    job_session.add(snapshot)
    job_session.flush()
    completed = IngestionJob(
        job_type="supply_chain_graph",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="g" * 64,
        deduplication_key=f"{key}:refresh:completed",
        state="completed",
        current_step="completed",
        graph_snapshot_id=snapshot.id,
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(completed)
    job_session.commit()

    result = await precompute_supply_chain_graph(
        job_session,
        company_id=job_company.id,
        services=precompute_services(job_backend),
    )

    assert result is not None and result.id == completed.id
    assert job_backend.calls == []


@pytest.mark.asyncio
async def test_failed_system_precompute_key_does_not_block_user_sync(
    job_session,
    job_company,
    job_backend,
) -> None:
    add_filing(job_session, job_company.id)
    job_backend.fail = True
    failed = await precompute_supply_chain_graph(
        job_session,
        company_id=job_company.id,
        services=precompute_services(job_backend),
    )
    assert failed is not None and failed.state == "failed"

    job_backend.fail = False
    principal = RequestPrincipal.guest("graph-guest", "graph-ip")
    response = await synchronize_supply_chain_graph(
        job_session,
        company=job_company,
        principal=principal,
        latest_accession=ACCESSION,
        force_refresh=False,
        services=GraphSynchronizationServices(
            quota_repository=SQLiteQuotaRepository(job_session),
            job_backend=job_backend,
            schema_version="graph-v1",
            prompt_version="graph-p6",
            model_id="deepseek-v4-flash",
            now=NOW,
        ),
    )

    assert response.status == "accepted"
    assert response.job is not None
    assert response.job.id != failed.id
    assert response.quota.used == 1
    job_session.refresh(failed)
    normal_key = graph_deduplication_key(
        job_company.id,
        ACCESSION,
        "graph-v1",
        "graph-p6",
        "deepseek-v4-flash",
    )
    assert failed.deduplication_key != normal_key
    assert len(job_session.exec(select(IngestionJob)).all()) == 2
