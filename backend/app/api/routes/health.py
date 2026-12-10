from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.api_versioning import LATEST_API_VERSION
from app.core.config import settings

router = APIRouter(prefix="/health")


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready"] = "ready"
    deployment_target: str
    api_version: str = LATEST_API_VERSION


@router.get("", response_model=LivenessResponse)
async def health() -> LivenessResponse:
    return LivenessResponse()


@router.get("/live", response_model=LivenessResponse)
async def liveness() -> LivenessResponse:
    return LivenessResponse()


@router.get("/ready", response_model=ReadinessResponse)
async def readiness() -> ReadinessResponse:
    return ReadinessResponse(deployment_target=settings.DEPLOYMENT_TARGET.value)
