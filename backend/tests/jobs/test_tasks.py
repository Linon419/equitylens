from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID

from rq import Retry

from app.jobs.errors import PipelineStepError
from app.jobs.tasks import (
    _prepare_retry,
    _trigger_system_graph_precompute,
    run_company_intelligence,
    run_filing_index,
    run_supply_chain_graph,
)
from app.models.job_model import IngestionJob
from app.quota.identity import RequestPrincipal
from app.quota.repository import SQLiteQuotaRepository
from app.quota.service import refund_job_analysis, reserve_job_analysis
from app.supply_chain.openai_agent import SupplyChainAgentError


class FakePipeline:
    def __init__(self, failure: PipelineStepError | None = None) -> None:
        self.failure = failure
        self.calls: list[str] = []

    async def _step(self, name: str) -> None:
        self.calls.append(name)
        if self.failure is not None:
            error = self.failure
            self.failure = None
            raise error

    async def download(self, job_id) -> None:
        await self._step("download")

    async def parse(self, job_id) -> None:
        await self._step("parse")

    async def analyze(self, job_id) -> None:
        await self._step("analyze")

    async def index(self, job_id) -> None:
        await self._step("index")

    async def verify(self, job_id) -> None:
        await self._step("verify")

    async def localize(self, job_id) -> None:
        await self._step("localize")


def install_pipeline(monkeypatch, pipeline: FakePipeline) -> None:
    @asynccontextmanager
    async def context(job_id):
        yield pipeline

    monkeypatch.setattr("app.jobs.tasks.pipeline_context", context)


class FakeGraphPipeline:
    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.job_ids = []

    async def run(self, job_id) -> None:
        self.job_ids.append(job_id)
        if self.failure is not None:
            raise self.failure


def install_graph_pipeline(monkeypatch, pipeline: FakeGraphPipeline) -> None:
    @asynccontextmanager
    async def context(job_id):
        yield pipeline

    monkeypatch.setattr("app.jobs.tasks.graph_pipeline_context", context)


def test_task_executes_durable_steps_in_order(monkeypatch) -> None:
    pipeline = FakePipeline()
    install_pipeline(monkeypatch, pipeline)

    result = run_company_intelligence("11111111-1111-4111-8111-111111111111")

    assert result is None
    assert pipeline.calls == [
        "download",
        "parse",
        "index",
        "analyze",
        "verify",
        "localize",
    ]


def test_filing_index_task_runs_shared_pipeline(monkeypatch) -> None:
    pipeline = FakeGraphPipeline()
    triggered: list[str] = []

    @asynccontextmanager
    async def context(job_id):
        yield pipeline

    monkeypatch.setattr("app.jobs.tasks.filing_index_pipeline_context", context)

    async def trigger(job_id) -> None:
        triggered.append(str(job_id))

    monkeypatch.setattr(
        "app.jobs.tasks._trigger_system_graph_precompute",
        trigger,
    )

    result = run_filing_index("11111111-1111-4111-8111-111111111111")

    assert result is None
    assert len(pipeline.job_ids) == 1
    assert triggered == ["11111111-1111-4111-8111-111111111111"]


def test_task_returns_bounded_retry_for_retryable_failure(monkeypatch) -> None:
    pipeline = FakePipeline(
        PipelineStepError("SEC_DATA_UNAVAILABLE", retryable=True)
    )
    install_pipeline(monkeypatch, pipeline)

    result = run_company_intelligence("11111111-1111-4111-8111-111111111111")

    assert isinstance(result, Retry)
    assert result.max == 3
    assert result.intervals == [30, 120, 300]


def test_task_records_fatal_failure_without_rq_retry(monkeypatch) -> None:
    pipeline = FakePipeline(
        PipelineStepError("INSUFFICIENT_EVIDENCE", retryable=False)
    )
    install_pipeline(monkeypatch, pipeline)

    result = run_company_intelligence("11111111-1111-4111-8111-111111111111")

    assert result is None


def test_graph_task_runs_complete_agent_pipeline(monkeypatch) -> None:
    pipeline = FakeGraphPipeline()
    install_graph_pipeline(monkeypatch, pipeline)

    result = run_supply_chain_graph("11111111-1111-4111-8111-111111111111")

    assert result is None
    assert [str(job_id) for job_id in pipeline.job_ids] == [
        "11111111-1111-4111-8111-111111111111"
    ]


def test_graph_task_captures_snapshot_id_before_context_closes(monkeypatch) -> None:
    class ExpiringSnapshot:
        active = True

        @property
        def id(self) -> UUID:
            if not self.active:
                raise RuntimeError("snapshot is detached")
            return UUID("22222222-2222-4222-8222-222222222222")

    snapshot = ExpiringSnapshot()

    class SnapshotPipeline:
        async def run(self, job_id):
            return snapshot

    @asynccontextmanager
    async def context(job_id):
        try:
            yield SnapshotPipeline()
        finally:
            snapshot.active = False

    verified: list[UUID] = []

    async def reverse_verification(snapshot_id: UUID) -> None:
        verified.append(snapshot_id)

    monkeypatch.setattr("app.jobs.tasks.graph_pipeline_context", context)
    monkeypatch.setattr(
        "app.jobs.tasks._run_reverse_verification",
        reverse_verification,
    )

    result = run_supply_chain_graph("11111111-1111-4111-8111-111111111111")

    assert result is None
    assert verified == [UUID("22222222-2222-4222-8222-222222222222")]


def test_graph_task_returns_retry_for_retryable_agent_failure(monkeypatch) -> None:
    pipeline = FakeGraphPipeline(
        SupplyChainAgentError("AGENT_PROVIDER_UNAVAILABLE", retryable=True)
    )
    install_graph_pipeline(monkeypatch, pipeline)
    scheduled: list[str] = []
    monkeypatch.setattr(
        "app.jobs.tasks._prepare_graph_retry",
        lambda job_id: scheduled.append(str(job_id)),
    )

    result = run_supply_chain_graph("11111111-1111-4111-8111-111111111111")

    assert isinstance(result, Retry)
    assert result.max == 3
    assert result.intervals == [30, 120, 300]
    assert scheduled == ["11111111-1111-4111-8111-111111111111"]


def test_graph_task_stops_retrying_fatal_agent_failure(monkeypatch) -> None:
    pipeline = FakeGraphPipeline(
        SupplyChainAgentError("AGENT_PROVIDER_REJECTED", retryable=False)
    )
    install_graph_pipeline(monkeypatch, pipeline)

    assert (
        run_supply_chain_graph("11111111-1111-4111-8111-111111111111") is None
    )


def test_graph_task_does_not_prepare_retry_when_rq_retries_exhausted(
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    pipeline = FakeGraphPipeline(
        SupplyChainAgentError("AGENT_PROVIDER_UNAVAILABLE", retryable=True)
    )
    install_graph_pipeline(monkeypatch, pipeline)
    scheduled: list[str] = []
    monkeypatch.setattr(
        "app.jobs.tasks._prepare_graph_retry",
        lambda job_id: scheduled.append(str(job_id)),
    )
    monkeypatch.setattr(
        "app.jobs.tasks.get_current_job",
        lambda: SimpleNamespace(number_of_retries=3),
    )

    result = run_supply_chain_graph("11111111-1111-4111-8111-111111111111")

    assert result is None
    assert scheduled == []


def test_graph_worker_retry_rereserves_quota_and_resumes_prior_stage(
    job_session,
    job_company,
) -> None:
    now = datetime(2026, 7, 14, 12, tzinfo=UTC)
    principal = RequestPrincipal.guest("worker-guest", "worker-ip")
    repository = SQLiteQuotaRepository(job_session)
    job = IngestionJob(
        job_type="supply_chain_graph",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash=principal.principal_hash,
        deduplication_key="worker-retry-graph",
        state="failed",
        current_step="localizing",
        error_code="AGENT_PROVIDER_UNAVAILABLE",
        retry_eligible=True,
        created_at=now,
        updated_at=now,
    )
    job_session.add(job)
    job_session.commit()
    reserve_job_analysis(repository, principal, job.id, now.date())
    refund_job_analysis(repository, job.id, now=now)
    job_session.commit()

    _prepare_retry(
        job_session,
        job.id,
        quota_repository=repository,
    )

    job_session.refresh(job)
    assert job.state == "verifying"
    assert job.current_step == "verifying"
    assert job.attempt_count == 1
    assert repository.lease_for_job(job.id).state == "reserved"


def test_system_graph_worker_retry_skips_quota_and_resumes_prior_stage(
    job_session,
    job_company,
) -> None:
    now = datetime(2026, 7, 14, 12, tzinfo=UTC)
    job = IngestionJob(
        job_type="supply_chain_graph",
        company_id=job_company.id,
        requested_by_type="system",
        requested_by_hash="s" * 64,
        deduplication_key="worker-retry-system-graph",
        state="failed",
        current_step="localizing",
        error_code="AGENT_PROVIDER_UNAVAILABLE",
        retry_eligible=True,
        created_at=now,
        updated_at=now,
    )
    job_session.add(job)
    job_session.commit()

    _prepare_retry(job_session, job.id)

    job_session.refresh(job)
    assert job.state == "verifying"
    assert job.current_step == "verifying"
    assert job.attempt_count == 1


def test_filing_index_precompute_failure_preserves_completed_job(
    monkeypatch,
    job_session,
    job_company,
) -> None:
    import asyncio

    now = datetime(2026, 7, 15, 10, tzinfo=UTC)
    job = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="g" * 64,
        deduplication_key="filing-precompute-failure",
        state="completed",
        current_step="completed",
        created_at=now,
        updated_at=now,
    )
    job_session.add(job)
    job_session.commit()

    monkeypatch.setattr("app.jobs.tasks.engine", job_session.get_bind())
    monkeypatch.setattr(
        "app.jobs.tasks.settings.SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED",
        True,
    )
    monkeypatch.setattr(
        "app.jobs.tasks.settings.REDIS_URL",
        "redis://localhost:6379/0",
    )

    async def failing_precompute(*args, **kwargs) -> None:
        del args, kwargs
        raise RuntimeError("graph dispatch unavailable")

    monkeypatch.setattr(
        "app.jobs.tasks.precompute_supply_chain_graph",
        failing_precompute,
    )

    asyncio.run(_trigger_system_graph_precompute(job.id))

    job_session.refresh(job)
    assert job.state == "completed"


def test_filing_index_precompute_skips_incomplete_job_and_triggers_completed_job(
    monkeypatch,
    job_session,
    job_company,
) -> None:
    import asyncio

    now = datetime(2026, 7, 15, 10, tzinfo=UTC)
    incomplete = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="g" * 64,
        deduplication_key="filing-precompute-incomplete",
        state="failed",
        current_step="embedding",
        created_at=now,
        updated_at=now,
    )
    completed = IngestionJob(
        job_type="filing_index",
        company_id=job_company.id,
        requested_by_type="guest",
        requested_by_hash="g" * 64,
        deduplication_key="filing-precompute-completed",
        state="completed",
        current_step="completed",
        created_at=now,
        updated_at=now,
    )
    job_session.add(incomplete)
    job_session.add(completed)
    job_session.commit()

    triggered: list[int] = []

    async def record_precompute(session, *, company_id: int, services) -> None:
        del session, services
        triggered.append(company_id)

    monkeypatch.setattr("app.jobs.tasks.engine", job_session.get_bind())
    monkeypatch.setattr(
        "app.jobs.tasks.settings.SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED",
        True,
    )
    monkeypatch.setattr(
        "app.jobs.tasks.settings.REDIS_URL",
        "redis://localhost:6379/0",
    )
    monkeypatch.setattr(
        "app.jobs.tasks.precompute_supply_chain_graph",
        record_precompute,
    )

    asyncio.run(_trigger_system_graph_precompute(incomplete.id))
    assert triggered == []

    asyncio.run(_trigger_system_graph_precompute(completed.id))
    assert triggered == [job_company.id]
