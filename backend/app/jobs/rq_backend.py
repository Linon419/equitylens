import asyncio
from typing import Any

from app.jobs.errors import JobDispatchError
from app.jobs.schemas import JobSubmission

RQ_TASKS = {
    "company_intelligence": ("app.jobs.tasks.run_company_intelligence", "job_id"),
    "supply_chain_graph": ("app.jobs.tasks.run_supply_chain_graph", "job_id"),
    "filing_index": ("app.jobs.tasks.run_filing_index", "job_id"),
    "reverse_verification": (
        "app.jobs.tasks.run_reverse_verification",
        "snapshot_id",
    ),
}
JOB_TIMEOUT_SECONDS = 1_800


class RQJobBackend:
    def __init__(self, queue: Any) -> None:
        self._queue = queue

    async def enqueue(
        self,
        *,
        job_type: str,
        payload: dict,
    ) -> JobSubmission:
        spec = RQ_TASKS.get(job_type)
        if spec is None:
            raise JobDispatchError("unsupported RQ job payload", retryable=False)
        task_name, arg_name = spec
        if set(payload) != {arg_name}:
            raise JobDispatchError("unsupported RQ job payload", retryable=False)
        item_id = str(payload[arg_name])
        provider_job_id = f"{job_type.replace('_', '-')}-{item_id}"
        try:
            existing = await asyncio.to_thread(
                self._queue.fetch_job,
                provider_job_id,
            )
            if existing is not None:
                status = await asyncio.to_thread(existing.get_status, refresh=True)
                status_value = getattr(status, "value", str(status))
                if status_value not in {
                    "failed",
                    "stopped",
                    "canceled",
                    "finished",
                }:
                    return JobSubmission(job_id=provider_job_id)
                await asyncio.to_thread(existing.delete)
            job = await asyncio.to_thread(
                self._queue.enqueue,
                task_name,
                kwargs={arg_name: item_id},
                job_id=provider_job_id,
                job_timeout=JOB_TIMEOUT_SECONDS,
                result_ttl=86_400,
                failure_ttl=604_800,
            )
        except Exception as error:
            raise JobDispatchError("RQ dispatch failed", retryable=True) from error
        return JobSubmission(job_id=str(job.id))
