from typing import Annotated

from fastapi import Depends

from app.api.deps.auth import QuotaRepositoryDep, SessionDep
from app.api.deps.jobs import JobBackendDep
from app.api.deps.market import SecDataProviderDep
from app.core.config import settings
from app.jobs.service import GraphSynchronizationServices
from app.supply_chain.repository import SqlSupplyChainGraphRepository
from app.supply_chain.reverse_verification import ReverseEdgeVerifier
from app.supply_chain.service import SupplyChainGraphService


def get_supply_chain_graph_service(
    session: SessionDep,
    quota_repository: QuotaRepositoryDep,
) -> SupplyChainGraphService:
    return SupplyChainGraphService(
        session=session,
        repository=SqlSupplyChainGraphRepository(session),
        quota_repository=quota_repository,
        guest_limit=settings.GUEST_DAILY_ANALYSIS_LIMIT,
        user_limit=settings.USER_DAILY_ANALYSIS_LIMIT,
    )


SupplyChainGraphServiceDep = Annotated[
    SupplyChainGraphService,
    Depends(get_supply_chain_graph_service),
]


def get_reverse_edge_verifier(
    session: SessionDep,
    sec_provider: SecDataProviderDep,
) -> ReverseEdgeVerifier:
    return ReverseEdgeVerifier(
        session,
        sec_provider,
        max_filing_bytes=settings.MAX_FILING_BYTES,
    )


ReverseEdgeVerifierDep = Annotated[
    ReverseEdgeVerifier,
    Depends(get_reverse_edge_verifier),
]


def get_graph_synchronization_services(
    quota_repository: QuotaRepositoryDep,
    backend: JobBackendDep,
) -> GraphSynchronizationServices:
    return GraphSynchronizationServices(
        quota_repository=quota_repository,
        job_backend=backend,
        schema_version=settings.SUPPLY_CHAIN_GRAPH_SCHEMA_VERSION,
        prompt_version=settings.SUPPLY_CHAIN_GRAPH_PROMPT_VERSION,
        model_id=settings.SUPPLY_CHAIN_GRAPH_MODEL,
        guest_limit=settings.GUEST_DAILY_ANALYSIS_LIMIT,
        user_limit=settings.USER_DAILY_ANALYSIS_LIMIT,
        ip_limit=settings.IP_DAILY_ANALYSIS_LIMIT,
    )


GraphSynchronizationServicesDep = Annotated[
    GraphSynchronizationServices,
    Depends(get_graph_synchronization_services),
]
