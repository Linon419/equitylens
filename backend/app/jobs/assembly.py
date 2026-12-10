from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import httpx
from sqlmodel import Session, select

from app.chat.rag.indexing import FilingIndexService, OpenAIEmbeddingProvider
from app.core.ai_clients import (
    create_chat_model,
    create_embedding_model,
    create_fast_chat_model,
)
from app.core.blob_storage import create_s3_client, create_vercel_blob_client
from app.core.config import Settings, settings
from app.filings.service import LatestAnnualFilingPreparer
from app.jobs._filing_index import FilingIndexJobPipeline
from app.jobs.pipeline import CompanyIntelligencePipeline
from app.models.company_model import Company
from app.providers.sec import SecDataProvider
from app.quota.repository import (
    PostgresQuotaRepository,
    QuotaRepository,
    SQLiteQuotaRepository,
)
from app.research.openai_generator import OpenAIIntelligenceGenerator
from app.supply_chain.artifacts import (
    S3GraphArtifactStore,
    VercelBlobGraphArtifactStore,
)
from app.supply_chain.collector import (
    OfficialSourceCollectorImpl,
    extract_pdf_text,
)
from app.supply_chain.contracts import (
    GraphArtifactStore,
    OfficialSourceCollector,
    SupplyChainAgent,
)
from app.supply_chain.entity_resolver import (
    CompanyDirectoryEntry,
    DeterministicEntityResolver,
)
from app.supply_chain.openai_agent import OpenAISupplyChainAgent
from app.supply_chain.pipeline import (
    SupplyChainGraphPipeline,
    SupplyChainPipelineServices,
)
from app.supply_chain.repository import SqlSupplyChainGraphRepository
from app.supply_chain.schemas import OfficialSourceDocument
from app.supply_chain.source_policy import PinnedDnsTransport, PinningHostResolver
from app.supply_chain.validator import validate_for_publication


def build_quota_repository(session: Session) -> QuotaRepository:
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        return PostgresQuotaRepository(session)
    return SQLiteQuotaRepository(session)


def build_embedding_provider(
    *, config: Settings | None = None
) -> OpenAIEmbeddingProvider:
    cfg = config or settings
    config_kwargs = {"config": config} if config is not None else {}
    return OpenAIEmbeddingProvider(
        create_embedding_model(
            model=cfg.CHAT_EMBEDDING_MODEL,
            dimensions=cfg.CHAT_EMBEDDING_DIMENSIONS,
            **config_kwargs,
        ),
        model_id=cfg.CHAT_EMBEDDING_MODEL,
        dimensions=cfg.CHAT_EMBEDDING_DIMENSIONS,
    )


def build_filing_index_service(
    session: Session,
    *,
    config: Settings | None = None,
) -> FilingIndexService:
    cfg = config or settings
    return FilingIndexService(
        session,
        build_embedding_provider(config=cfg),
        chunk_schema_version=cfg.CHAT_INDEX_SCHEMA_VERSION,
        target_tokens=cfg.CHAT_CHUNK_TARGET_TOKENS,
        overlap_tokens=cfg.CHAT_CHUNK_OVERLAP_TOKENS,
        minimum_final_tokens=cfg.CHAT_CHUNK_MIN_FINAL_TOKENS,
    )


def build_entity_resolver(session: Session) -> DeterministicEntityResolver:
    companies = session.exec(select(Company).order_by(Company.id)).all()
    return DeterministicEntityResolver(
        tuple(
            CompanyDirectoryEntry(
                company_id=company.id,
                symbol=company.symbol,
                cik=company.cik,
                legal_name=company.name,
            )
            for company in companies
            if company.id is not None
        )
    )


def build_graph_artifact_store(
    *, config: Settings | None = None
) -> GraphArtifactStore:
    cfg = config or settings
    if cfg.OBJECT_STORAGE_PROVIDER.value == "s3":
        required = (
            cfg.S3_ENDPOINT_URL,
            cfg.S3_BUCKET,
            cfg.S3_ACCESS_KEY_ID,
            cfg.S3_SECRET_ACCESS_KEY,
        )
        if not all(required):
            raise RuntimeError("S3 graph artifact storage is not configured")
        endpoint, bucket, access_key, secret_key = required
        assert endpoint is not None
        assert bucket is not None
        assert access_key is not None
        assert secret_key is not None
        client = create_s3_client(
            endpoint,
            access_key,
            secret_key,
            "us-east-1",
        )
        return S3GraphArtifactStore(
            client=client,
            bucket=bucket,
            prefix=cfg.GRAPH_ARTIFACT_PREFIX,
        )
    if cfg.OBJECT_STORAGE_PROVIDER.value == "vercel_blob":
        token = cfg.BLOB_READ_WRITE_TOKEN
        if token is None:
            raise RuntimeError("Vercel graph artifact storage is not configured")
        return VercelBlobGraphArtifactStore(
            client=create_vercel_blob_client(token),
            prefix=cfg.GRAPH_ARTIFACT_PREFIX,
        )
    raise RuntimeError("Graph artifact storage provider is unsupported")


def build_supply_chain_agent(
    *, config: Settings | None = None
) -> OpenAISupplyChainAgent:
    cfg = config or settings
    model_id = cfg.SUPPLY_CHAIN_GRAPH_MODEL
    config_kwargs = {"config": config} if config is not None else {}
    return OpenAISupplyChainAgent(
        model=create_fast_chat_model(
            model=model_id,
            temperature=0,
            timeout=cfg.SUPPLY_CHAIN_GRAPH_STAGE_TIMEOUT_SECONDS,
            max_tokens=cfg.SUPPLY_CHAIN_GRAPH_MAX_OUTPUT_TOKENS,
            max_retries=0,
            **config_kwargs,
        ),
        model_id=model_id,
        schema_version=cfg.SUPPLY_CHAIN_GRAPH_SCHEMA_VERSION,
        prompt_version=cfg.SUPPLY_CHAIN_GRAPH_PROMPT_VERSION,
        stage_timeout_seconds=cfg.SUPPLY_CHAIN_GRAPH_STAGE_TIMEOUT_SECONDS,
        max_source_tokens=cfg.SUPPLY_CHAIN_GRAPH_EVIDENCE_TOKEN_BUDGET,
        structured_output_method=cfg.LLM_STRUCTURED_OUTPUT_METHOD.value,
    )


def build_official_source_collector(
    sec_provider: SecDataProvider,
    *,
    client: httpx.AsyncClient,
    artifact_store: GraphArtifactStore,
    resolver: PinningHostResolver,
    pdf_text_extractor: Callable[[bytes], str] = extract_pdf_text,
    preloaded_documents: Sequence[OfficialSourceDocument] = (),
    config: Settings | None = None,
) -> OfficialSourceCollectorImpl:
    cfg = config or settings
    return OfficialSourceCollectorImpl(
        sec_provider=sec_provider,
        client=client,
        artifact_store=artifact_store,
        resolver=resolver,
        user_agent=cfg.SEC_USER_AGENT,
        source_limit=cfg.SUPPLY_CHAIN_GRAPH_SOURCE_LIMIT,
        per_source_bytes=min(
            cfg.MAX_FILING_BYTES,
            cfg.SUPPLY_CHAIN_GRAPH_SOURCE_BYTES,
        ),
        total_source_bytes=cfg.SUPPLY_CHAIN_GRAPH_SOURCE_BYTES,
        min_host_interval=0.1,
        pdf_text_extractor=pdf_text_extractor,
        preloaded_documents=list(preloaded_documents),
    )


@asynccontextmanager
async def official_source_collector_context(
    sec_provider: SecDataProvider,
    *,
    artifact_store: GraphArtifactStore,
    pdf_text_extractor: Callable[[bytes], str] = extract_pdf_text,
    preloaded_documents: Sequence[OfficialSourceDocument] = (),
    config: Settings | None = None,
) -> AsyncIterator[OfficialSourceCollectorImpl]:
    resolver = PinningHostResolver()
    async with httpx.AsyncClient(
        timeout=30,
        follow_redirects=False,
        transport=PinnedDnsTransport(resolver),
    ) as client:
        yield build_official_source_collector(
            sec_provider,
            client=client,
            artifact_store=artifact_store,
            resolver=resolver,
            pdf_text_extractor=pdf_text_extractor,
            preloaded_documents=preloaded_documents,
            config=config,
        )


def build_company_intelligence_pipeline(
    session: Session,
    *,
    sec_provider: SecDataProvider,
    config: Settings | None = None,
) -> CompanyIntelligencePipeline:
    cfg = config or settings
    config_kwargs = {"config": config} if config is not None else {}
    model = create_chat_model(model=cfg.RESEARCH_MODEL, **config_kwargs)
    generator = OpenAIIntelligenceGenerator(
        model,
        cfg.RESEARCH_MODEL,
        structured_output_method=cfg.LLM_STRUCTURED_OUTPUT_METHOD.value,
    )
    return CompanyIntelligencePipeline(
        session,
        sec_provider,
        generator,
        schema_version=cfg.RESEARCH_SCHEMA_VERSION,
        prompt_version=cfg.RESEARCH_PROMPT_VERSION,
        max_filing_bytes=cfg.MAX_FILING_BYTES,
        indexer=build_filing_index_service(session, config=cfg),
    )


def build_filing_index_pipeline(
    session: Session,
    *,
    sec_provider: SecDataProvider,
    config: Settings | None = None,
) -> FilingIndexJobPipeline:
    cfg = config or settings
    return FilingIndexJobPipeline(
        session,
        build_filing_index_service(session, config=cfg),
        LatestAnnualFilingPreparer(
            session,
            sec_provider,
            max_bytes=cfg.MAX_FILING_BYTES,
        ),
    )


def build_supply_chain_graph_pipeline(
    session: Session,
    *,
    collector: OfficialSourceCollector,
    agent: SupplyChainAgent,
    quota_repository: QuotaRepository,
    config: Settings | None = None,
) -> SupplyChainGraphPipeline:
    cfg = config or settings
    return SupplyChainGraphPipeline(
        SupplyChainPipelineServices(
            session=session,
            collector=collector,
            agent=agent,
            resolver=build_entity_resolver(session),
            repository=SqlSupplyChainGraphRepository(session),
            quota_repository=quota_repository,
            validator=validate_for_publication,
            schema_version=cfg.SUPPLY_CHAIN_GRAPH_SCHEMA_VERSION,
            prompt_version=cfg.SUPPLY_CHAIN_GRAPH_PROMPT_VERSION,
            model_id=cfg.SUPPLY_CHAIN_GRAPH_MODEL,
            min_nodes=cfg.SUPPLY_CHAIN_GRAPH_MIN_NODES,
            max_nodes=cfg.SUPPLY_CHAIN_GRAPH_MAX_NODES,
            evidence_threshold=cfg.SUPPLY_CHAIN_GRAPH_EVIDENCE_THRESHOLD,
        )
    )


async def aclose_managed_resources(*resources: Any) -> None:
    """Close owned async clients reachable through assembled pipelines/stores."""
    seen: set[int] = set()
    stack = list(resources)
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        aclose = getattr(current, "aclose", None)
        if callable(aclose):
            await aclose()
            continue
        for attr in ("_model", "_client", "_generator", "_indexer", "_embeddings"):
            child = getattr(current, attr, None)
            if child is not None:
                stack.append(child)
