from datetime import UTC, date, datetime

import pytest
from sqlmodel import select

from app.chat.rag.indexing import FilingIndexResult
from app.jobs._filing_index import (
    FilingIndexJobPipeline,
    FilingIndexSynchronizationServices,
    filing_index_deduplication_key,
    synchronize_filing_index,
)
from app.models.chat_model import FilingChunk
from app.models.job_model import AgentDailyUsage, IngestionJob
from app.models.research_model import Filing, FilingSection
from app.quota.identity import RequestPrincipal

NOW = datetime(2026, 7, 15, 10, tzinfo=UTC)
ACCESSION = "0000320193-25-000079"


class FakeIndexer:
    def __init__(self, filing_id=None, failure: Exception | None = None) -> None:
        self.filing_id = filing_id
        self.failure = failure
        self.company_ids: list[int] = []

    async def index_latest(self, *, company_id: int) -> FilingIndexResult:
        self.company_ids.append(company_id)
        if self.failure is not None:
            raise self.failure
        return FilingIndexResult(
            filing_id=self.filing_id,
            chunk_count=1,
            indexed_sections=1,
            reused_sections=0,
        )


class FakePreparer:
    def __init__(self) -> None:
        self.company_ids: list[int] = []

    async def prepare_latest(self, *, company_id: int) -> Filing:
        self.company_ids.append(company_id)
        return Filing(company_id=company_id, accession_number=ACCESSION)


def add_filing(job_session, company_id: int):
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
    job_session.add(filing)
    job_session.flush()
    section = FilingSection(
        filing_id=filing.id,
        heading="Business",
        source_anchor="item-1",
        ordinal=0,
        text="Business evidence.",
    )
    job_session.add(section)
    job_session.commit()
    return filing, section


@pytest.mark.asyncio
async def test_sync_accepts_and_deduplicates_without_agent_quota(
    job_session,
    job_company,
    job_backend,
) -> None:
    filing, _section = add_filing(job_session, job_company.id)
    principal = RequestPrincipal.guest("index-guest", "index-ip")
    services = FilingIndexSynchronizationServices(
        job_backend=job_backend,
        schema_version="filing-chunk.v1",
        embedding_model="text-embedding-3-small",
        now=NOW,
    )

    first = await synchronize_filing_index(
        job_session,
        company=job_company,
        principal=principal,
        filing=filing,
        services=services,
    )
    duplicate = await synchronize_filing_index(
        job_session,
        company=job_company,
        principal=principal,
        filing=filing,
        services=services,
    )

    assert first.status == "accepted"
    assert first.job is not None and first.job.result_kind == "filing_index"
    assert duplicate.status == "active_job"
    assert duplicate.job is not None and duplicate.job.id == first.job.id
    assert job_backend.calls == [str(first.job.id), str(first.job.id)]
    assert job_session.exec(select(AgentDailyUsage)).all() == []


@pytest.mark.asyncio
async def test_sync_reuses_complete_index_without_dispatch(
    job_session,
    job_company,
    job_backend,
) -> None:
    filing, section = add_filing(job_session, job_company.id)
    job_session.add(
        FilingChunk(
            company_id=job_company.id,
            filing_id=filing.id,
            section_id=section.id,
            ordinal=0,
            text="Business evidence.",
            token_count=2,
            content_hash="a" * 64,
            chunk_schema_version="filing-chunk.v1",
            embedding_model="text-embedding-3-small",
            embedding=[0.0] * 1_536,
        )
    )
    job_session.commit()

    response = await synchronize_filing_index(
        job_session,
        company=job_company,
        principal=RequestPrincipal.guest("index-guest", "index-ip"),
        filing=filing,
        services=FilingIndexSynchronizationServices(
            job_backend=job_backend,
            schema_version="filing-chunk.v1",
            embedding_model="text-embedding-3-small",
            now=NOW,
        ),
    )

    assert response.status == "ready"
    assert response.filing_id == filing.id
    assert job_backend.calls == []


@pytest.mark.asyncio
async def test_sync_requeues_retryable_failed_job(
    job_session,
    job_company,
    job_backend,
) -> None:
    filing, _section = add_filing(job_session, job_company.id)
    key = filing_index_deduplication_key(
        job_company.id,
        ACCESSION,
        "filing-chunk.v1",
        "text-embedding-3-small",
    )
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="first-requester",
        deduplication_key=key,
        state="failed",
        current_step="chunking",
        error_code="FILING_INDEX_FAILED",
        retry_eligible=True,
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(job)
    job_session.commit()

    response = await synchronize_filing_index(
        job_session,
        company=job_company,
        principal=RequestPrincipal.guest("second-requester", "index-ip"),
        filing=filing,
        services=FilingIndexSynchronizationServices(
            job_backend=job_backend,
            schema_version="filing-chunk.v1",
            embedding_model="text-embedding-3-small",
            now=NOW,
        ),
    )

    assert response.status == "accepted"
    assert response.job is not None and response.job.id == job.id
    assert response.job.state == "preparing"
    assert response.job.attempt_count == 1
    assert len(job_backend.calls) == 1


@pytest.mark.asyncio
async def test_sync_preserves_terminal_non_retryable_failed_job(
    job_session,
    job_company,
    job_backend,
) -> None:
    filing, _section = add_filing(job_session, job_company.id)
    key = filing_index_deduplication_key(
        job_company.id,
        ACCESSION,
        "filing-chunk.v1",
        "text-embedding-3-small",
    )
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="first-requester",
        deduplication_key=key,
        state="failed",
        current_step="embedding",
        error_code="FILING_INDEX_INVALID_EMBEDDING",
        retry_eligible=False,
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(job)
    job_session.commit()

    response = await synchronize_filing_index(
        job_session,
        company=job_company,
        principal=RequestPrincipal.guest("second-requester", "index-ip"),
        filing=filing,
        services=FilingIndexSynchronizationServices(
            job_backend=job_backend,
            schema_version="filing-chunk.v1",
            embedding_model="text-embedding-3-small",
            now=NOW,
        ),
    )

    job_session.refresh(job)
    assert response.status == "active_job"
    assert response.job is not None and response.job.id == job.id
    assert job.state == "failed"
    assert job.error_code == "FILING_INDEX_INVALID_EMBEDDING"
    assert job_backend.calls == []


@pytest.mark.asyncio
async def test_filing_index_pipeline_completes_all_states(
    job_session,
    job_company,
) -> None:
    filing, _section = add_filing(job_session, job_company.id)
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="index-guest",
        deduplication_key="filing-index:test",
        state="queued",
        current_step="queued",
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(job)
    job_session.commit()
    indexer = FakeIndexer(filing.id)

    await FilingIndexJobPipeline(job_session, indexer).run(job.id)
    job_session.refresh(job)

    assert job.state == "completed"
    assert job.current_step == "completed"
    assert indexer.company_ids == [job_company.id]


@pytest.mark.asyncio
async def test_filing_index_pipeline_prepares_before_indexing(
    job_session,
    job_company,
) -> None:
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="index-guest",
        deduplication_key="filing-index:prepare",
        state="queued",
        current_step="queued",
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(job)
    job_session.commit()
    preparer = FakePreparer()
    indexer = FakeIndexer()

    await FilingIndexJobPipeline(job_session, indexer, preparer).run(job.id)
    job_session.refresh(job)

    assert job.state == "completed"
    assert preparer.company_ids == [job_company.id]
    assert indexer.company_ids == [job_company.id]


def test_filing_index_pipeline_resumes_retryable_failed_stage(
    job_session,
    job_company,
) -> None:
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="index-guest",
        deduplication_key="filing-index:retry",
        state="failed",
        current_step="embedding",
        error_code="CHAT_EMBEDDING_FAILED",
        retry_eligible=True,
        created_at=NOW,
        updated_at=NOW,
    )
    job_session.add(job)
    job_session.commit()
    pipeline = FilingIndexJobPipeline(job_session, FakeIndexer())

    pipeline.resume_retry(job.id)
    job_session.refresh(job)

    assert job.state == "chunking"
    assert job.current_step == "chunking"
    assert job.attempt_count == 1
    assert job.error_code is None
