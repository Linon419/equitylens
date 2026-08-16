"""Quota-free, idempotent graph jobs created from indexed annual filings."""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.jobs._graph_sync import graph_deduplication_key
from app.jobs.errors import JobDispatchError
from app.jobs.schemas import JobBackend
from app.jobs.state import prior_state
from app.models.job_model import IngestionJob
from app.models.research_model import Filing
from app.models.supply_chain_model import SupplyChainGraphSnapshot

SYSTEM_GRAPH_REQUESTER_HASH = hashlib.sha256(
    b"equitylens:supply-chain-graph:system"
).hexdigest()
_ANNUAL_FORMS = ("10-K", "20-F", "40-F")
_TERMINAL_JOB_STATES = ("completed", "failed")
_PUBLIC_GRAPH_STATES = ("completed", "insufficient_evidence")


@dataclass(frozen=True)
class GraphPrecomputeServices:
    job_backend: JobBackend
    schema_version: str
    prompt_version: str
    model_id: str
    enabled: bool = True
    now: datetime | None = None


async def precompute_supply_chain_graph(
    session: Session,
    *,
    company_id: int,
    services: GraphPrecomputeServices,
) -> IngestionJob | None:
    """Create or reuse the one system graph job for the latest annual filing."""

    if not services.enabled:
        return None
    filing = session.exec(
        select(Filing)
        .where(
            Filing.company_id == company_id,
            Filing.form.in_(_ANNUAL_FORMS),
        )
        .order_by(Filing.filed_at.desc(), Filing.id.desc())
    ).first()
    if filing is None:
        return None

    now = _as_utc(services.now or datetime.now(UTC))
    key = graph_deduplication_key(
        company_id,
        filing.accession_number,
        services.schema_version,
        services.prompt_version,
        services.model_id,
    )
    existing = _job_by_key(session, key, lock=True)
    if existing is not None:
        if _is_retryable_system_job(existing):
            _reset_system_job(existing, now)
            session.add(existing)
            session.commit()
            await _dispatch_system_job(session, existing, services.job_backend, now)
        return existing
    reusable = _active_or_reusable_job(session, company_id=company_id, key=key)
    if reusable is not None:
        return reusable

    job = IngestionJob(
        job_type="supply_chain_graph",
        company_id=company_id,
        requested_by_type="system",
        requested_by_hash=SYSTEM_GRAPH_REQUESTER_HASH,
        deduplication_key=key,
        state="queued",
        current_step="queued",
        created_at=now,
        updated_at=now,
    )
    try:
        session.add(job)
        session.commit()
        session.refresh(job)
    except IntegrityError:
        session.rollback()
        existing = _job_by_key(session, key, lock=True)
        if existing is None:
            raise
        return existing

    await _dispatch_system_job(session, job, services.job_backend, now)
    return job


def _job_by_key(
    session: Session,
    key: str,
    *,
    lock: bool = False,
) -> IngestionJob | None:
    statement = select(IngestionJob).where(IngestionJob.deduplication_key == key)
    if lock:
        statement = statement.with_for_update()
    return session.exec(statement).first()


def _is_retryable_system_job(job: IngestionJob) -> bool:
    return job.requested_by_type == "system" and (
        job.state == "failed"
        or job.error_code == "JOB_DISPATCH_FAILED"
        or (job.state == "queued" and job.provider_run_id is None)
    )


def _active_or_reusable_job(
    session: Session,
    *,
    company_id: int,
    key: str,
) -> IngestionJob | None:
    active = session.exec(
        select(IngestionJob)
        .where(
            IngestionJob.company_id == company_id,
            IngestionJob.job_type == "supply_chain_graph",
            IngestionJob.state.not_in(_TERMINAL_JOB_STATES),
        )
        .order_by(IngestionJob.created_at.desc())
    ).first()
    if active is not None:
        return active
    return session.exec(
        select(IngestionJob)
        .join(
            SupplyChainGraphSnapshot,
            SupplyChainGraphSnapshot.id == IngestionJob.graph_snapshot_id,
        )
        .where(
            IngestionJob.job_type == "supply_chain_graph",
            IngestionJob.state == "completed",
            IngestionJob.deduplication_key.startswith(key),
            SupplyChainGraphSnapshot.status.in_(_PUBLIC_GRAPH_STATES),
        )
        .order_by(IngestionJob.updated_at.desc())
    ).first()


def _reset_system_job(job: IngestionJob, now: datetime) -> None:
    if job.state == "failed":
        job.state = prior_state(job.job_type, job.current_step)
        job.current_step = job.state
    job.attempt_count += 1
    job.error_code = None
    job.provider_run_id = None
    job.retry_eligible = True
    job.updated_at = now


async def _dispatch_system_job(
    session: Session,
    job: IngestionJob,
    backend: JobBackend,
    now: datetime,
) -> None:
    try:
        submission = await backend.enqueue(
            job_type=job.job_type,
            payload={"job_id": str(job.id)},
        )
    except JobDispatchError as error:
        job.state = "failed"
        job.error_code = "JOB_DISPATCH_FAILED"
        job.retry_eligible = error.retryable
        job.provider_run_id = None
    else:
        job.provider_run_id = submission.job_id
        job.error_code = None
    job.updated_at = now
    session.add(job)
    session.commit()
    session.refresh(job)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


__all__ = [
    "GraphPrecomputeServices",
    "SYSTEM_GRAPH_REQUESTER_HASH",
    "precompute_supply_chain_graph",
]
