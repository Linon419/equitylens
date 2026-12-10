import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID

import httpx
from loguru import logger
from rq import Retry, get_current_job
from sqlmodel import Session, select

from app.core.config import settings
from app.core.database import create_database_engine
from app.filings.sec_client import SecClient
from app.jobs._filing_index import FilingIndexJobPipeline
from app.jobs._graph_precompute import (
    GraphPrecomputeServices,
    precompute_supply_chain_graph,
)
from app.jobs.assembly import (
    aclose_managed_resources,
    build_company_intelligence_pipeline,
    build_filing_index_pipeline,
    build_graph_artifact_store,
    build_quota_repository,
    build_supply_chain_agent,
    build_supply_chain_graph_pipeline,
    official_source_collector_context,
)
from app.jobs.errors import PipelineStepError
from app.jobs.pipeline import CompanyIntelligencePipeline
from app.jobs.rq_backend import RQJobBackend
from app.jobs.state import prior_state
from app.models.company_model import Company
from app.models.job_model import IngestionJob
from app.quota.service import rereserve_job_analysis
from app.supply_chain.artifacts import GraphArtifactError
from app.supply_chain.collector import SourceCollectionError
from app.supply_chain.filing_cache import build_cached_filing_source
from app.supply_chain.openai_agent import SupplyChainAgentError
from app.supply_chain.pipeline import SupplyChainGraphPipeline
from app.supply_chain.repository import GraphPublicationError
from app.supply_chain.reverse_verification import verify_snapshot_edges

engine = create_database_engine(settings.SYNC_DATABASE_URI)


def run_company_intelligence(job_id: str) -> Retry | None:
    try:
        asyncio.run(_run_pipeline(UUID(job_id)))
    except PipelineStepError as error:
        if error.retryable:
            return _bounded_retry()
    return None


def run_supply_chain_graph(job_id: str) -> Retry | None:
    try:
        asyncio.run(_run_graph_pipeline(UUID(job_id)))
    except (SourceCollectionError, SupplyChainAgentError) as error:
        if error.retryable:
            retry = _bounded_retry()
            if _has_remaining_rq_retries(retry):
                _prepare_graph_retry(UUID(job_id))
                return retry
    except GraphPublicationError:
        retry = _bounded_retry()
        if _has_remaining_rq_retries(retry):
            _prepare_graph_retry(UUID(job_id))
            return retry
    return None


def run_reverse_verification(snapshot_id: str) -> Retry | None:
    """Corroborate a published snapshot's potential edges from seller filings."""
    try:
        asyncio.run(_run_reverse_verification(UUID(snapshot_id)))
    except Exception:
        logger.warning("Reverse verification sweep failed for {}", snapshot_id)
    return None


def run_filing_index(job_id: str) -> Retry | None:
    try:
        asyncio.run(_run_filing_index_pipeline(UUID(job_id)))
    except PipelineStepError as error:
        logger.warning(
            "Filing index job failed: job_id={} error_code={} retryable={}",
            job_id,
            error.code,
            error.retryable,
        )
        if error.retryable:
            return _bounded_retry()
    return None


async def _run_pipeline(job_id: UUID) -> None:
    async with pipeline_context(job_id) as pipeline:
        await pipeline.download(job_id)
        await pipeline.parse(job_id)
        await pipeline.index(job_id)
        await pipeline.analyze(job_id)
        await pipeline.verify(job_id)
        await pipeline.localize(job_id)


async def _run_graph_pipeline(job_id: UUID) -> None:
    async with graph_pipeline_context(job_id) as pipeline:
        snapshot = await pipeline.run(job_id)
        snapshot_id = snapshot.id if snapshot is not None else None
    # The graph is public at this point, so the sweep never delays first paint.
    # A resumed job that short-circuits returns no snapshot; nothing to sweep.
    if snapshot_id is None:
        return
    # Failures here leave edges `potential` rather than failing the graph job.
    try:
        await _run_reverse_verification(snapshot_id)
    except Exception:
        logger.warning("Reverse verification skipped for snapshot {}", snapshot_id)


async def _run_reverse_verification(snapshot_id: UUID) -> None:
    with Session(engine) as session:
        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=False,
        ) as sec_client:
            sec = SecClient(
                sec_client,
                settings.SEC_USER_AGENT,
                max_filing_bytes=settings.MAX_FILING_BYTES,
            )
            await verify_snapshot_edges(
                session,
                sec,
                snapshot_id=snapshot_id,
                pace_seconds=settings.REVERSE_VERIFICATION_PACE_SECONDS,
            )


async def _run_filing_index_pipeline(job_id: UUID) -> None:
    async with filing_index_pipeline_context(job_id) as pipeline:
        await pipeline.run(job_id)
    await _trigger_system_graph_precompute(job_id)


async def _trigger_system_graph_precompute(job_id: UUID) -> None:
    if not settings.SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED:
        return
    if settings.REDIS_URL is None:
        logger.warning("Graph precompute skipped: REDIS_URL is not configured")
        return
    with Session(engine) as session:
        job = session.get(IngestionJob, job_id)
        if job is None or job.state != "completed":
            return
        connection = None
        try:
            from redis import Redis
            from rq import Queue

            connection = Redis.from_url(settings.REDIS_URL)
            backend = RQJobBackend(
                Queue(
                    "company-intelligence",
                    connection=connection,
                )
            )
            await precompute_supply_chain_graph(
                session,
                company_id=job.company_id,
                services=GraphPrecomputeServices(
                    job_backend=backend,
                    schema_version=settings.SUPPLY_CHAIN_GRAPH_SCHEMA_VERSION,
                    prompt_version=settings.SUPPLY_CHAIN_GRAPH_PROMPT_VERSION,
                    model_id=settings.SUPPLY_CHAIN_GRAPH_MODEL,
                    enabled=settings.SUPPLY_CHAIN_GRAPH_PRECOMPUTE_ENABLED,
                ),
            )
        except Exception:
            logger.exception("Graph precompute failed for filing job {}", job_id)
        finally:
            if connection is not None:
                connection.close()
                connection.connection_pool.disconnect()


@asynccontextmanager
async def pipeline_context(
    job_id: UUID,
) -> AsyncIterator[CompanyIntelligencePipeline]:
    with Session(engine) as session:
        _prepare_retry(session, job_id)
        async with httpx.AsyncClient(timeout=30) as client:
            sec = SecClient(
                client,
                settings.SEC_USER_AGENT,
                max_filing_bytes=settings.MAX_FILING_BYTES,
            )
            pipeline = build_company_intelligence_pipeline(
                session,
                sec_provider=sec,
                config=settings,
            )
            try:
                yield pipeline
            finally:
                await aclose_managed_resources(pipeline)


@asynccontextmanager
async def filing_index_pipeline_context(
    job_id: UUID,
) -> AsyncIterator[FilingIndexJobPipeline]:
    with Session(engine) as session:
        _prepare_retry(session, job_id)
        async with httpx.AsyncClient(timeout=30) as client:
            sec = SecClient(
                client,
                settings.SEC_USER_AGENT,
                max_filing_bytes=settings.MAX_FILING_BYTES,
            )
            pipeline = build_filing_index_pipeline(
                session,
                sec_provider=sec,
                config=settings,
            )
            try:
                yield pipeline
            finally:
                await aclose_managed_resources(pipeline)


@asynccontextmanager
async def graph_pipeline_context(
    job_id: UUID,
) -> AsyncIterator[SupplyChainGraphPipeline]:
    with Session(engine) as session:
        quota = build_quota_repository(session)
        _prepare_retry(session, job_id, quota_repository=quota)
        artifact_store = build_graph_artifact_store(config=settings)
        agent = None
        try:
            preloaded_documents = []
            job = session.get(IngestionJob, job_id)
            company = (
                session.get(Company, job.company_id) if job is not None else None
            )
            if company is not None:
                try:
                    cached_filing = await build_cached_filing_source(
                        session,
                        artifact_store,
                        company=company,
                        max_chars=(
                            settings.SUPPLY_CHAIN_GRAPH_EVIDENCE_TOKEN_BUDGET * 4
                        ),
                    )
                except GraphArtifactError:
                    logger.warning(
                        "Parsed filing cache unavailable for graph job {}",
                        job_id,
                    )
                else:
                    if cached_filing is not None:
                        preloaded_documents.append(cached_filing)
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False
            ) as sec_client:
                sec = SecClient(
                    sec_client,
                    settings.SEC_USER_AGENT,
                    max_filing_bytes=settings.MAX_FILING_BYTES,
                )
                async with official_source_collector_context(
                    sec,
                    artifact_store=artifact_store,
                    preloaded_documents=preloaded_documents,
                    config=settings,
                ) as collector:
                    agent = build_supply_chain_agent(config=settings)
                    yield build_supply_chain_graph_pipeline(
                        session,
                        collector=collector,
                        agent=agent,
                        quota_repository=quota,
                        config=settings,
                    )
        finally:
            await aclose_managed_resources(agent, artifact_store)


def _prepare_retry(
    session: Session,
    job_id: UUID,
    *,
    quota_repository=None,
) -> None:
    job = session.exec(
        select(IngestionJob)
        .where(IngestionJob.id == job_id)
        .with_for_update()
    ).first()
    if job is None:
        raise PipelineStepError("JOB_NOT_FOUND", retryable=False)
    if job.state != "failed":
        return
    if not job.retry_eligible:
        raise PipelineStepError(
            job.error_code or "JOB_RETRY_UNAVAILABLE",
            retryable=False,
        )
    if (
        job.job_type == "supply_chain_graph"
        and job.requested_by_type != "system"
        and (
            quota_repository is None
            or not rereserve_job_analysis(
                quota_repository,
                job.id,
                now=datetime.now(UTC),
            )
        )
    ):
        raise PipelineStepError(
            "GRAPH_QUOTA_RERESERVATION_FAILED",
            retryable=False,
        )
    job.state = prior_state(job.job_type, job.current_step)
    job.current_step = job.state
    job.attempt_count += 1
    job.error_code = None
    session.add(job)
    session.commit()


def _prepare_graph_retry(job_id: UUID) -> None:
    """Keep a delayed RQ retry visible as active and reserve its quota lease."""
    with Session(engine) as session:
        _prepare_retry(
            session,
            job_id,
            quota_repository=build_quota_repository(session),
        )


def _has_remaining_rq_retries(retry: Retry) -> bool:
    current_job = get_current_job()
    if current_job is None:
        return True
    return (current_job.number_of_retries or 0) < retry.max


def _bounded_retry() -> Retry:
    return Retry(max=3, interval=[30, 120, 300])
