from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends

from app.core.config import settings
from app.jobs.rq_backend import RQJobBackend
from app.jobs.schemas import JobBackend


async def get_job_backend() -> AsyncIterator[JobBackend]:
    from redis import Redis
    from rq import Queue

    if settings.REDIS_URL is None:
        raise RuntimeError("REDIS_URL is required for the RQ backend")
    connection = Redis.from_url(settings.REDIS_URL)
    queue = Queue(
        "company-intelligence",
        connection=connection,
    )
    try:
        yield RQJobBackend(queue)
    finally:
        connection.close()
        connection.connection_pool.disconnect()


JobBackendDep = Annotated[JobBackend, Depends(get_job_backend)]
