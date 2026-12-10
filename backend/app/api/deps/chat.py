from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import Depends
from openai import AsyncOpenAI
from pydantic_ai.models import Model
from pydantic_ai.models.openai import (
    OpenAIChatModel,
    OpenAIChatModelSettings,
    OpenAIResponsesModel,
    OpenAIResponsesModelSettings,
)
from pydantic_ai.providers.openai import OpenAIProvider

from app.api.deps.auth import SessionDep
from app.chat.agent.fallbacks import DeterministicCompanyRouter
from app.chat.agent.pydantic_agents import PydanticAIAnswerAgent, PydanticAIIntentRouter
from app.chat.context.structured_context import StructuredContextService
from app.chat.context.structured_repository import SqlStructuredContextRepository
from app.chat.contracts import StructuredContextProvider
from app.chat.evidence_pipeline import (
    CompanyResearchEvidencePipeline,
    DeterministicConversationSummarizer,
)
from app.chat.market.yahoo_market_analysis import YahooMarketAnalysisProvider
from app.chat.quota import ChatQuotaService, SqlChatQuotaRepository
from app.chat.rag.indexing import LangChainEmbeddingProvider
from app.chat.rag.retrieval import (
    DeterministicQueryRewriter,
    HybridFilingRetriever,
    SqlFilingChunkRepository,
)
from app.chat.repository import ConversationRepository
from app.chat.service import CompanyResearchChatService
from app.chat.web.artifacts import (
    ChatArtifactStore,
    S3ChatArtifactStore,
    VercelBlobChatArtifactStore,
    WebArtifactArchive,
)
from app.chat.web.tavily_discovery import TavilyWebSearchProvider
from app.chat.web.web_discovery import OpenAIWebSearchProvider, SourceClassifier
from app.chat.web.web_fetcher import PinnedWebPageFetcher
from app.chat.web.web_search import BoundedWebSearchService
from app.core.ai_clients import (
    create_embedding_model,
    create_fast_chat_model,
    create_responses_client,
)
from app.core.blob_storage import (
    get_cached_s3_client,
    get_cached_vercel_blob_client,
)
from app.core.config import MarketDataProviderName, settings


def get_chat_embedding_provider() -> LangChainEmbeddingProvider:
    return LangChainEmbeddingProvider(
        create_embedding_model(
            model=settings.CHAT_EMBEDDING_MODEL,
            dimensions=settings.CHAT_EMBEDDING_DIMENSIONS,
        ),
        model_id=settings.CHAT_EMBEDDING_MODEL,
        dimensions=settings.CHAT_EMBEDDING_DIMENSIONS,
    )


ChatEmbeddingProviderDep = Annotated[
    LangChainEmbeddingProvider,
    Depends(get_chat_embedding_provider),
]


def get_chat_repository(session: SessionDep) -> ConversationRepository:
    return ConversationRepository(session)


ChatRepositoryDep = Annotated[
    ConversationRepository,
    Depends(get_chat_repository),
]


def get_chat_quota_service(session: SessionDep) -> ChatQuotaService:
    return ChatQuotaService(
        SqlChatQuotaRepository(session),
        guest_limit=settings.CHAT_GUEST_DAILY_LIMIT,
        user_limit=settings.CHAT_USER_DAILY_LIMIT,
    )


ChatQuotaServiceDep = Annotated[
    ChatQuotaService,
    Depends(get_chat_quota_service),
]


def get_chat_context_provider(session: SessionDep) -> StructuredContextProvider:
    return StructuredContextService(
        session,
        repository=SqlStructuredContextRepository(
            session,
            chunk_schema_version=settings.CHAT_INDEX_SCHEMA_VERSION,
            embedding_model=settings.CHAT_EMBEDDING_MODEL,
        ),
    )


ChatContextProviderDep = Annotated[
    StructuredContextProvider,
    Depends(get_chat_context_provider),
]


async def get_chat_openai_client() -> AsyncIterator[AsyncOpenAI | None]:
    client = AsyncOpenAI(
        api_key=settings.LLM_API_KEY_VALUE,
        base_url=settings.LLM_BASE_URL_VALUE,
        organization=settings.LLM_ORGANIZATION,
        max_retries=0,
    )
    try:
        yield client
    finally:
        await client.close()


ChatOpenAIClientDep = Annotated[
    AsyncOpenAI | None,
    Depends(get_chat_openai_client),
]


def get_chat_retriever(
    session: SessionDep,
    embeddings: ChatEmbeddingProviderDep,
) -> HybridFilingRetriever:
    return HybridFilingRetriever(
        SqlFilingChunkRepository(
            session,
            embedding_dimensions=settings.CHAT_EMBEDDING_DIMENSIONS,
            chunk_schema_version=settings.CHAT_INDEX_SCHEMA_VERSION,
            embedding_model=settings.CHAT_EMBEDDING_MODEL,
        ),
        embeddings,
        DeterministicQueryRewriter(),
        candidate_limit=settings.CHAT_RETRIEVAL_CANDIDATES,
        max_chunks=settings.CHAT_RETRIEVAL_MAX_CHUNKS,
        max_per_section=settings.CHAT_RETRIEVAL_MAX_PER_SECTION,
        token_budget=settings.CHAT_RETRIEVAL_TOKEN_BUDGET,
        rrf_k=settings.CHAT_RRF_K,
    )


ChatRetrieverDep = Annotated[
    HybridFilingRetriever,
    Depends(get_chat_retriever),
]


def get_chat_artifact_store() -> ChatArtifactStore:
    prefix = settings.CHAT_WEB_ARTIFACT_PREFIX
    if settings.OBJECT_STORAGE_PROVIDER.value == "s3":
        required = (
            settings.S3_ENDPOINT_URL,
            settings.S3_BUCKET,
            settings.S3_ACCESS_KEY_ID,
            settings.S3_SECRET_ACCESS_KEY,
        )
        if not all(required):
            raise RuntimeError("S3 chat artifact storage is not configured")
        endpoint, bucket, access_key, secret_key = required
        assert endpoint and bucket and access_key and secret_key
        return S3ChatArtifactStore(
            get_cached_s3_client(
                endpoint,
                access_key,
                secret_key,
                "us-east-1",
            ),
            bucket=bucket,
            prefix=prefix,
        )
    token = settings.BLOB_READ_WRITE_TOKEN
    if settings.OBJECT_STORAGE_PROVIDER.value == "vercel_blob" and token:
        return VercelBlobChatArtifactStore(
            get_cached_vercel_blob_client(token),
            prefix=prefix,
        )
    raise RuntimeError("Chat artifact storage provider is unsupported")


ChatArtifactStoreDep = Annotated[
    ChatArtifactStore,
    Depends(get_chat_artifact_store),
]


async def get_chat_web_search_service(
    store: ChatArtifactStoreDep,
) -> AsyncIterator[BoundedWebSearchService]:
    fetcher = PinnedWebPageFetcher.create(
        user_agent=settings.SEC_USER_AGENT,
        max_bytes=min(settings.MAX_FILING_BYTES, 1_500_000),
        max_model_chars=40_000,
        min_host_interval=0.25,
    )
    provider_client: httpx.AsyncClient | AsyncOpenAI | None = None
    try:
        if settings.CHAT_WEB_SEARCH_PROVIDER.value == "tavily":
            provider_client = httpx.AsyncClient(timeout=30)
            provider = TavilyWebSearchProvider(
                create_fast_chat_model(
                    model=settings.CHAT_MODEL,
                    temperature=0,
                    timeout=60,
                    max_retries=0,
                ),
                provider_client,
                api_key=settings.TAVILY_API_KEY,
                model_id=settings.CHAT_MODEL,
                max_queries=settings.CHAT_WEB_MAX_QUERIES,
                max_results=settings.CHAT_TAVILY_MAX_RESULTS,
                search_depth=settings.CHAT_TAVILY_SEARCH_DEPTH.value,
                structured_output_method=(settings.LLM_STRUCTURED_OUTPUT_METHOD.value),
            )
        else:
            provider_client = create_responses_client()
            provider = OpenAIWebSearchProvider(
                provider_client,
                model_id=settings.CHAT_MODEL,
                max_queries=settings.CHAT_WEB_MAX_QUERIES,
            )
        yield BoundedWebSearchService(
            provider,
            fetcher,
            WebArtifactArchive(
                store,
                prefix=settings.CHAT_WEB_ARTIFACT_PREFIX,
            ),
            classifier=SourceClassifier(
                trusted_secondary_hosts=(
                    "reuters.com",
                    "ft.com",
                    "wsj.com",
                    "bloomberg.com",
                    "finance.yahoo.com",
                )
            ),
            max_queries=settings.CHAT_WEB_MAX_QUERIES,
            max_pages=settings.CHAT_WEB_MAX_PAGES,
        )
    finally:
        await fetcher.aclose()
        if isinstance(provider_client, httpx.AsyncClient):
            await provider_client.aclose()
        elif provider_client is not None:
            await provider_client.close()


ChatWebSearchServiceDep = Annotated[
    BoundedWebSearchService,
    Depends(get_chat_web_search_service),
]


def get_chat_evidence_pipeline(
    session: SessionDep,
    retriever: ChatRetrieverDep,
    web_search: ChatWebSearchServiceDep,
) -> CompanyResearchEvidencePipeline:
    market_analysis = None
    if settings.MARKET_DATA_PROVIDER == MarketDataProviderName.YAHOO:
        market_analysis = YahooMarketAnalysisProvider()
    return CompanyResearchEvidencePipeline(
        SqlStructuredContextRepository(
            session,
            chunk_schema_version=settings.CHAT_INDEX_SCHEMA_VERSION,
            embedding_model=settings.CHAT_EMBEDDING_MODEL,
        ),
        retriever,
        web_search,
        market_analysis,
    )


ChatEvidencePipelineDep = Annotated[
    CompanyResearchEvidencePipeline,
    Depends(get_chat_evidence_pipeline),
]


def get_chat_answer_agent(
    client: ChatOpenAIClientDep,
) -> PydanticAIAnswerAgent:
    if client is None:
        raise RuntimeError("Chat model client is unavailable")
    return PydanticAIAnswerAgent(
        _pydantic_chat_model(
            client,
            max_tokens=4_000,
            timeout=55,
        ),
        structured_output_method=settings.LLM_STRUCTURED_OUTPUT_METHOD.value,
    )


ChatAnswerAgentDep = Annotated[
    PydanticAIAnswerAgent,
    Depends(get_chat_answer_agent),
]


def get_chat_intent_router(
    client: AsyncOpenAI | None = Depends(get_chat_openai_client),  # noqa: B008
) -> DeterministicCompanyRouter | PydanticAIIntentRouter:
    if client is None:
        return DeterministicCompanyRouter()
    return PydanticAIIntentRouter(
        _pydantic_chat_model(
            client,
            max_tokens=1_000,
            timeout=15,
        ),
        structured_output_method=settings.LLM_STRUCTURED_OUTPUT_METHOD.value,
    )


ChatIntentRouterDep = Annotated[
    DeterministicCompanyRouter | PydanticAIIntentRouter,
    Depends(get_chat_intent_router),
]


def _pydantic_chat_model(
    client: AsyncOpenAI,
    *,
    max_tokens: int,
    timeout: float,
) -> Model:
    provider = OpenAIProvider(openai_client=client)
    if settings.LLM_API_KEY is not None or settings.LLM_BASE_URL is not None:
        return OpenAIChatModel(
            settings.CHAT_MODEL,
            provider=provider,
            settings=OpenAIChatModelSettings(
                temperature=0,
                max_tokens=max_tokens,
                timeout=timeout,
                extra_body=_pydantic_thinking_body(),
            ),
        )
    return OpenAIResponsesModel(
        settings.CHAT_MODEL,
        provider=provider,
        settings=OpenAIResponsesModelSettings(
            max_tokens=max_tokens,
            timeout=timeout,
            openai_store=False,
        ),
    )


def _pydantic_thinking_body() -> object | None:
    if not settings.CHAT_MODEL.startswith("deepseek-v4-"):
        return None
    if (settings.LLM_BASE_URL_VALUE or "").rstrip("/") != "https://api.deepseek.com":
        return None
    if settings.LLM_THINKING.value == "disabled":
        return {"thinking": {"type": "disabled"}}
    return {"reasoning": {"effort": settings.LLM_THINKING_EFFORT.value}}


def get_chat_service(
    session: SessionDep,
    repository: ChatRepositoryDep,
    quota: ChatQuotaServiceDep,
    context_provider: ChatContextProviderDep,
    evidence_pipeline: ChatEvidencePipelineDep,
    intent_router: ChatIntentRouterDep,
    answer_agent: ChatAnswerAgentDep,
) -> CompanyResearchChatService:
    return CompanyResearchChatService(
        session,
        repository=repository,
        quota=quota,
        context_provider=context_provider,
        evidence_pipeline=evidence_pipeline,
        intent_router=intent_router,
        answer_agent=answer_agent,
        summarizer=DeterministicConversationSummarizer(),
    )


ChatServiceDep = Annotated[
    CompanyResearchChatService,
    Depends(get_chat_service),
]
