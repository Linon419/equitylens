import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib import robotparser
from urllib.parse import urlsplit

import httpx

from app.core.errors import DomainError
from app.providers.contracts import OfficialSourceDiscoveryProvider
from app.providers.sec import FilingContent, FilingReference
from app.supply_chain._collector_catalog import (
    MAX_DISCOVERY_ANCHORS,
)
from app.supply_chain._collector_catalog import (
    build_catalog as _build_catalog,
)
from app.supply_chain._collector_catalog import (
    discover_issuer_links as _discover_issuer_links,
)
from app.supply_chain._collector_catalog import (
    merge_preloaded_documents as _merge_preloaded_documents,
)
from app.supply_chain._collector_catalog import (
    select_catalog_sources as _select_catalog_sources,
)
from app.supply_chain._collector_text import (
    HTML_TYPES,
    PDF_TYPES,
    TEXT_TYPES,
    SourceCollectionError,
    extract_official_text,
    extract_pdf_text,
)
from app.supply_chain._collector_text import (
    decode_http_content as _decode_http_content,
)
from app.supply_chain._collector_text import (
    decompress_artifact as _decompress_artifact,
)
from app.supply_chain._collector_text import (
    normalized_content_type as _normalized_content_type,
)
from app.supply_chain._collector_text import (
    prepare_artifact as _prepare_artifact,
)
from app.supply_chain._collector_text import (
    raise_for_status as _raise_for_status,
)
from app.supply_chain.artifacts import GraphArtifactError
from app.supply_chain.contracts import GraphArtifactStore
from app.supply_chain.schemas import (
    CompanyIdentity,
    OfficialSourceDocument,
    OfficialSourceMetadata,
    SourceType,
)
from app.supply_chain.source_policy import (
    SEC_HOSTS,
    HostResolver,
    SourcePolicyError,
    SourceUrlPolicy,
    ValidatedSourceUrl,
)

SUPPORTED_SOURCE_TYPES = frozenset(
    {"sec_filing", "annual_report", "ir_page", "official_press_release"}
)
ROBOTS_LIMIT = 64 * 1024

__all__ = [
    "HTML_TYPES",
    "MAX_DISCOVERY_ANCHORS",
    "PDF_TYPES",
    "ROBOTS_LIMIT",
    "SUPPORTED_SOURCE_TYPES",
    "TEXT_TYPES",
    "OfficialSourceCollectorImpl",
    "PreparedOfficialSourceTools",
    "SourceCollectionError",
    "extract_official_text",
    "extract_pdf_text",
]


@dataclass(frozen=True, slots=True)
class _CollectedResponse:
    status_code: int
    headers: httpx.Headers
    content: bytes


@dataclass(slots=True)
class _SourceByteBudget:
    remaining: int


class OfficialSourceCollectorImpl:
    def __init__(
        self,
        *,
        sec_provider: OfficialSourceDiscoveryProvider,
        client: httpx.AsyncClient,
        artifact_store: GraphArtifactStore,
        resolver: HostResolver,
        user_agent: str,
        source_limit: int,
        per_source_bytes: int,
        total_source_bytes: int,
        max_model_chars: int = 300_000,
        max_decompression_ratio: float = 40.0,
        min_host_interval: float = 0.0,
        max_concurrent_fetches: int = 4,
        preloaded_documents: Sequence[OfficialSourceDocument] = (),
        monotonic: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], Awaitable[None]] = asyncio.sleep,
        pdf_text_extractor: Callable[[bytes], str] | None = None,
    ) -> None:
        if not 1 <= source_limit <= 24:
            raise SourceCollectionError("SOURCE_LIMIT_INVALID")
        if per_source_bytes < 1 or total_source_bytes < 1:
            raise SourceCollectionError("SOURCE_BYTE_LIMIT_INVALID")
        if max_model_chars < 20:
            raise SourceCollectionError("SOURCE_TEXT_LIMIT_INVALID")
        if max_decompression_ratio < 1:
            raise SourceCollectionError("SOURCE_DECOMPRESSION_RATIO_INVALID")
        if min_host_interval < 0:
            raise SourceCollectionError("SOURCE_PACING_INVALID")
        if not 1 <= max_concurrent_fetches <= 8:
            raise SourceCollectionError("SOURCE_CONCURRENCY_INVALID")
        self._sec_provider = sec_provider
        self._client = client
        self._artifact_store = artifact_store
        self._resolver = resolver
        self._user_agent = user_agent.strip()
        if not self._user_agent:
            raise SourceCollectionError("SOURCE_USER_AGENT_INVALID")
        self._source_limit = source_limit
        self._per_source_bytes = per_source_bytes
        self._total_source_bytes = total_source_bytes
        self._max_model_chars = max_model_chars
        self._max_decompression_ratio = max_decompression_ratio
        self._min_host_interval = min_host_interval
        self._max_concurrent_fetches = max_concurrent_fetches
        self._preloaded_documents = tuple(preloaded_documents)
        self._monotonic = monotonic
        self._sleeper = sleeper
        self._pdf_text_extractor = pdf_text_extractor

    async def prepare_catalog(
        self,
        *,
        company: CompanyIdentity,
    ) -> "PreparedOfficialSourceTools":
        failure = False
        submissions: dict[str, Any] = {}
        try:
            submissions = await self._sec_provider.get_submissions(company.cik)
        except Exception:
            failure = True
        if failure or not isinstance(submissions, dict):
            raise SourceCollectionError(
                "SOURCE_PROVIDER_UNAVAILABLE",
                retryable=True,
            )
        bootstrap_policy = SourceUrlPolicy(issuer_hosts=company.official_hosts)
        try:
            catalog, filings, discovery_ids = _build_catalog(
                company=company,
                submissions=submissions,
                policy=bootstrap_policy,
                limit=self._source_limit,
            )
            catalog, filings, discovery_ids, preloaded = _merge_preloaded_documents(
                catalog,
                filings,
                discovery_ids,
                self._preloaded_documents,
                limit=self._source_limit,
            )
        except (AttributeError, TypeError, ValueError):
            raise SourceCollectionError(
                "SOURCE_PROVIDER_INVALID",
                retryable=True,
            ) from None
        anchored_hosts = tuple(
            sorted(
                {
                    urlsplit(source.canonical_url).hostname
                    for source in catalog
                    if source.source_type != "sec_filing"
                    and urlsplit(source.canonical_url).hostname is not None
                }
            )
        )
        policy = SourceUrlPolicy(issuer_hosts=anchored_hosts)
        tools = PreparedOfficialSourceTools(
            company=company,
            catalog=catalog,
            filings=filings,
            discovery_ids=discovery_ids,
            sec_provider=self._sec_provider,
            client=self._client,
            artifact_store=self._artifact_store,
            resolver=self._resolver,
            policy=policy,
            user_agent=self._user_agent,
            source_limit=self._source_limit,
            per_source_bytes=self._per_source_bytes,
            total_source_bytes=self._total_source_bytes,
            max_model_chars=self._max_model_chars,
            max_decompression_ratio=self._max_decompression_ratio,
            min_host_interval=self._min_host_interval,
            max_concurrent_fetches=self._max_concurrent_fetches,
            monotonic=self._monotonic,
            sleeper=self._sleeper,
            pdf_text_extractor=self._pdf_text_extractor,
            initial_documents=preloaded,
        )
        await tools.discover_issuer_documents()
        return tools


class PreparedOfficialSourceTools:
    def __init__(
        self,
        *,
        company: CompanyIdentity,
        catalog: list[OfficialSourceMetadata],
        filings: dict[str, FilingReference],
        discovery_ids: tuple[str, ...],
        sec_provider: OfficialSourceDiscoveryProvider,
        client: httpx.AsyncClient,
        artifact_store: GraphArtifactStore,
        resolver: HostResolver,
        policy: SourceUrlPolicy,
        user_agent: str,
        source_limit: int,
        per_source_bytes: int,
        total_source_bytes: int,
        max_model_chars: int,
        max_decompression_ratio: float,
        min_host_interval: float,
        max_concurrent_fetches: int,
        monotonic: Callable[[], float],
        sleeper: Callable[[float], Awaitable[None]],
        pdf_text_extractor: Callable[[bytes], str] | None,
        initial_documents: Sequence[OfficialSourceDocument],
    ) -> None:
        self._company = company
        self._catalog = {source.source_id: source for source in catalog}
        self._filings = filings
        self._discovery_ids = discovery_ids
        self._sec_provider = sec_provider
        self._client = client
        self._artifact_store = artifact_store
        self._resolver = resolver
        self._policy = policy
        self._user_agent = user_agent
        self._per_source_bytes = per_source_bytes
        self._total_source_bytes = total_source_bytes
        self._max_model_chars = max_model_chars
        self._max_decompression_ratio = max_decompression_ratio
        self._min_host_interval = min_host_interval
        self._monotonic = monotonic
        self._sleeper = sleeper
        self._pdf_text_extractor = pdf_text_extractor
        self._source_limit = source_limit
        self._fetched = {document.source_id: document for document in initial_documents}
        self._protected_ids = frozenset(
            document.source_id for document in initial_documents
        )
        self._remaining_total = total_source_bytes
        self._robots: dict[str, robotparser.RobotFileParser] = {}
        self._last_request: dict[str, float] = {}
        self._pace_lock = asyncio.Lock()
        self._fetch_semaphore = asyncio.Semaphore(max_concurrent_fetches)
        self._fetch_locks: dict[str, asyncio.Lock] = {}

    async def discover_issuer_documents(self) -> None:
        discoveries = await asyncio.gather(
            *(
                self._discover_issuer_source(source_id)
                for source_id in self._discovery_ids
            )
        )
        for discovered in discoveries:
            existing_urls = {source.canonical_url for source in self._catalog.values()}
            for metadata in discovered:
                if metadata.canonical_url in existing_urls:
                    continue
                self._catalog[metadata.source_id] = metadata
                existing_urls.add(metadata.canonical_url)
        self._trim_catalog()

    async def _discover_issuer_source(
        self,
        source_id: str,
    ) -> list[OfficialSourceMetadata]:
        try:
            document = await self.fetch_official_source(source_id=source_id)
            if document.content_type not in HTML_TYPES:
                return []
            compressed = await self._artifact_store.get(
                artifact_key=document.artifact_key
            )
            body = await asyncio.to_thread(
                _decompress_artifact,
                compressed,
                byte_limit=self._per_source_bytes,
            )
        except (GraphArtifactError, OSError, SourceCollectionError):
            return []
        return await asyncio.to_thread(
            _discover_issuer_links,
            body,
            index=document,
            company=self._company,
            policy=self._policy,
            limit=self._source_limit,
        )

    def _trim_catalog(self) -> None:
        selected = _select_catalog_sources(
            tuple(self._catalog.values()),
            limit=self._source_limit,
            discovery_ids=self._discovery_ids,
            protected_ids=self._protected_ids,
        )
        self._catalog = {source.source_id: source for source in selected}
        self._filings = {
            source_id: filing
            for source_id, filing in self._filings.items()
            if source_id in self._catalog
        }

    async def list_official_sources(
        self,
        *,
        company: CompanyIdentity,
        query: str,
        source_types: tuple[SourceType, ...],
    ) -> list[OfficialSourceMetadata]:
        if (
            company.company_id != self._company.company_id
            or company.cik != self._company.cik
        ):
            raise SourceCollectionError("SOURCE_COMPANY_MISMATCH")
        requested_types = set(source_types)
        if not requested_types or not requested_types <= SUPPORTED_SOURCE_TYPES:
            raise SourceCollectionError("SOURCE_TYPE_UNSUPPORTED")
        terms = tuple(term.casefold() for term in re.findall(r"[A-Za-z0-9]+", query))

        def score(source: OfficialSourceMetadata) -> tuple[int, int, str]:
            haystack = (
                f"{source.title} {source.publisher} {source.source_type}".casefold()
            )
            matches = sum(term in haystack for term in terms)
            type_rank = {
                "sec_filing": 0,
                "annual_report": 1,
                "ir_page": 2,
                "official_press_release": 3,
            }[source.source_type]
            return (-matches, type_rank, source.source_id)

        selected = [
            source
            for source in self._catalog.values()
            if source.source_type in requested_types
        ]
        return sorted(selected, key=score)

    async def fetch_official_source(
        self,
        *,
        source_id: str,
    ) -> OfficialSourceDocument:
        lock = self._fetch_locks.setdefault(source_id, asyncio.Lock())
        async with self._fetch_semaphore, lock:
            return await self._fetch_official_source(source_id)

    async def _fetch_official_source(
        self,
        source_id: str,
    ) -> OfficialSourceDocument:
        existing = self._fetched.get(source_id)
        if existing is not None:
            return existing
        metadata = self._catalog.get(source_id)
        if metadata is None:
            raise SourceCollectionError("SOURCE_NOT_IN_CATALOG")
        if self._remaining_total <= 0:
            raise SourceCollectionError("SOURCE_RUN_BYTE_BUDGET_EXCEEDED")
        budget = _SourceByteBudget(self._per_source_bytes)
        validated = await self._authorize(metadata.canonical_url)
        filing = self._filings.get(source_id)
        if filing is None:
            body, content_type = await self._download(
                validated,
                budget=budget,
            )
        else:
            body, content_type = await self._download_sec_filing(
                filing,
                expected=validated,
                budget=budget,
            )
        text = (
            await asyncio.to_thread(
                extract_official_text,
                body,
                content_type=content_type,
                pdf_text_extractor=self._pdf_text_extractor,
            )
        )[: self._max_model_chars]
        if len(text.strip()) < 20:
            raise SourceCollectionError("SOURCE_TEXT_EMPTY")
        digest, compressed, compressed_digest = await asyncio.to_thread(
            _prepare_artifact,
            body,
        )
        try:
            artifact_key = await self._artifact_store.put(
                object_key=f"sha256/{digest}.gz",
                body=compressed,
                content_type="application/gzip",
                sha256=compressed_digest,
            )
        except GraphArtifactError:
            raise SourceCollectionError(
                "SOURCE_ARTIFACT_UNAVAILABLE",
                retryable=True,
            ) from None
        document = OfficialSourceDocument(
            **metadata.model_dump(),
            content_hash=digest,
            artifact_key=artifact_key,
            content_type=content_type,
            body_text=text,
        )
        self._fetched[source_id] = document
        return document

    def selected_documents(
        self,
        source_ids: Sequence[str],
    ) -> list[OfficialSourceDocument]:
        documents: list[OfficialSourceDocument] = []
        for source_id in source_ids:
            document = self._fetched.get(source_id)
            if document is None:
                if source_id not in self._catalog:
                    raise SourceCollectionError("SOURCE_NOT_IN_CATALOG")
                raise SourceCollectionError("SOURCE_NOT_FETCHED")
            documents.append(document)
        return documents

    async def _authorize(self, url: str) -> ValidatedSourceUrl:
        try:
            return await self._policy.authorize(url, self._resolver)
        except SourcePolicyError as error:
            raise SourceCollectionError(error.code) from None

    async def _download(
        self,
        initial: ValidatedSourceUrl,
        *,
        budget: _SourceByteBudget,
    ) -> tuple[bytes, str]:
        _, response, _ = await self._request_with_redirects(
            initial,
            budget=budget,
            budget_code="SOURCE_BYTE_BUDGET_EXCEEDED",
            enforce_robots=True,
        )
        _raise_for_status(response.status_code)
        content_type = _normalized_content_type(response.headers.get("content-type"))
        decoded_limit = len(response.content) + min(
            budget.remaining,
            self._remaining_total,
        )
        body = await asyncio.to_thread(
            _decode_http_content,
            response.content,
            content_encoding=response.headers.get("content-encoding", ""),
            byte_limit=decoded_limit,
            max_ratio=self._max_decompression_ratio,
        )
        self._consume_bytes(
            budget,
            max(0, len(body) - len(response.content)),
            budget_code="SOURCE_BYTE_BUDGET_EXCEEDED",
        )
        return body, content_type

    async def _download_sec_filing(
        self,
        filing: FilingReference,
        *,
        expected: ValidatedSourceUrl,
        budget: _SourceByteBudget,
    ) -> tuple[bytes, str]:
        max_bytes = min(budget.remaining, self._remaining_total)
        global_limit = self._remaining_total <= budget.remaining
        await self._pace(expected.hostname)
        try:
            content = await self._sec_provider.download_official_filing(
                filing,
                max_bytes=max_bytes,
            )
        except Exception as error:
            if isinstance(error, DomainError) and error.code == "FILING_TOO_LARGE":
                self._consume_bytes(
                    budget,
                    max_bytes,
                    budget_code="SOURCE_BYTE_BUDGET_EXCEEDED",
                )
                code = (
                    "SOURCE_RUN_BYTE_BUDGET_EXCEEDED"
                    if global_limit
                    else "SOURCE_BYTE_BUDGET_EXCEEDED"
                )
                raise SourceCollectionError(code) from None
            retryable = isinstance(error, DomainError) and (
                error.status_code >= 500 or bool((error.details or {}).get("retryable"))
            )
            raise SourceCollectionError(
                "SOURCE_FETCH_UNAVAILABLE",
                retryable=retryable,
            ) from None
        if not isinstance(content, FilingContent):
            raise SourceCollectionError(
                "SOURCE_PROVIDER_INVALID",
                retryable=True,
            )
        returned = await self._authorize(content.source_url)
        if (
            returned.hostname not in SEC_HOSTS
            or returned.normalized_url != expected.normalized_url
        ):
            raise SourceCollectionError("SOURCE_PROVIDER_INVALID", retryable=True)
        self._consume_bytes(
            budget,
            len(content.body),
            budget_code="SOURCE_BYTE_BUDGET_EXCEEDED",
        )
        return content.body, _normalized_content_type(content.content_type)

    async def _request_with_redirects(
        self,
        initial: ValidatedSourceUrl,
        *,
        budget: _SourceByteBudget,
        budget_code: str,
        enforce_robots: bool,
        request_limit: int | None = None,
    ) -> tuple[ValidatedSourceUrl, _CollectedResponse, int | None]:
        current = initial
        remaining_limit = request_limit
        for redirect_count in range(4):
            if enforce_robots and current.hostname not in SEC_HOSTS:
                await self._require_robots_allowed(current, budget)
            await self._pace(current.hostname)
            effective_limit = budget.remaining
            if remaining_limit is not None:
                effective_limit = min(effective_limit, remaining_limit)
            response = await self._request(
                current.normalized_url,
                budget=budget,
                request_limit=effective_limit,
                budget_code=budget_code,
            )
            if remaining_limit is not None:
                remaining_limit -= len(response.content)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if redirect_count >= 3 or location is None:
                    raise SourceCollectionError("SOURCE_REDIRECT_LIMIT")
                try:
                    current = await self._policy.authorize_redirect(
                        current=current,
                        location=location,
                        redirect_count=redirect_count + 1,
                        resolver=self._resolver,
                    )
                except SourcePolicyError as error:
                    raise SourceCollectionError(error.code) from None
                continue
            return current, response, remaining_limit
        raise SourceCollectionError("SOURCE_REDIRECT_LIMIT")

    async def _request(
        self,
        url: str,
        *,
        budget: _SourceByteBudget,
        request_limit: int,
        budget_code: str,
    ) -> _CollectedResponse:
        failure: Exception | None = None
        response: _CollectedResponse | None = None
        try:
            async with self._client.stream(
                "GET",
                url,
                headers={
                    "User-Agent": self._user_agent,
                    "Accept": "text/html,text/plain,application/pdf;q=0.9",
                },
                follow_redirects=False,
            ) as streamed:
                chunks: list[bytes] = []
                remaining_limit = request_limit
                if streamed.is_stream_consumed:
                    content = streamed.content
                    if len(content) > remaining_limit:
                        self._consume_bytes(
                            budget,
                            remaining_limit,
                            budget_code=budget_code,
                        )
                        raise SourceCollectionError(budget_code)
                    self._consume_bytes(
                        budget,
                        len(content),
                        budget_code=budget_code,
                    )
                    chunks.append(content)
                else:
                    async for chunk in streamed.aiter_raw():
                        if len(chunk) > remaining_limit:
                            self._consume_bytes(
                                budget,
                                remaining_limit,
                                budget_code=budget_code,
                            )
                            raise SourceCollectionError(budget_code)
                        self._consume_bytes(
                            budget,
                            len(chunk),
                            budget_code=budget_code,
                        )
                        remaining_limit -= len(chunk)
                        chunks.append(chunk)
                response = _CollectedResponse(
                    status_code=streamed.status_code,
                    headers=streamed.headers,
                    content=b"".join(chunks),
                )
        except SourceCollectionError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as error:
            failure = error
        if failure is not None or response is None:
            raise SourceCollectionError(
                "SOURCE_FETCH_UNAVAILABLE",
                retryable=True,
            )
        return response

    def _consume_bytes(
        self,
        budget: _SourceByteBudget,
        size: int,
        *,
        budget_code: str,
    ) -> None:
        if size <= 0:
            return
        if size > self._remaining_total:
            consumed = self._remaining_total
            self._remaining_total = 0
            budget.remaining = max(0, budget.remaining - consumed)
            raise SourceCollectionError("SOURCE_RUN_BYTE_BUDGET_EXCEEDED")
        if size > budget.remaining:
            self._remaining_total -= budget.remaining
            budget.remaining = 0
            raise SourceCollectionError(budget_code)
        self._remaining_total -= size
        budget.remaining -= size

    async def _require_robots_allowed(
        self,
        source: ValidatedSourceUrl,
        budget: _SourceByteBudget,
    ) -> None:
        rules = self._robots.get(source.hostname)
        if rules is None:
            robots_url = f"https://{source.hostname}/robots.txt"
            validated = await self._authorize(robots_url)
            _, response, remaining_limit = await self._request_with_redirects(
                validated,
                budget=budget,
                budget_code="SOURCE_ROBOTS_TOO_LARGE",
                enforce_robots=False,
                request_limit=ROBOTS_LIMIT,
            )
            if response.status_code == 404:
                lines: list[str] = []
            else:
                _raise_for_status(response.status_code)
                assert remaining_limit is not None
                decoded_limit = len(response.content) + min(
                    remaining_limit,
                    budget.remaining,
                    self._remaining_total,
                )
                robots_body = await asyncio.to_thread(
                    _decode_http_content,
                    response.content,
                    content_encoding=response.headers.get("content-encoding", ""),
                    byte_limit=decoded_limit,
                    max_ratio=self._max_decompression_ratio,
                )
                self._consume_bytes(
                    budget,
                    max(0, len(robots_body) - len(response.content)),
                    budget_code="SOURCE_ROBOTS_TOO_LARGE",
                )
                lines = robots_body.decode("utf-8", errors="replace").splitlines()
            rules = robotparser.RobotFileParser()
            rules.set_url(robots_url)
            rules.parse(lines)
            self._robots[source.hostname] = rules
        if not rules.can_fetch(self._user_agent, source.normalized_url):
            raise SourceCollectionError("SOURCE_ROBOTS_DISALLOWED")

    async def _pace(self, hostname: str) -> None:
        if self._min_host_interval == 0:
            return
        async with self._pace_lock:
            now = self._monotonic()
            previous = self._last_request.get(hostname)
            if previous is not None:
                delay = self._min_host_interval - (now - previous)
                if delay > 0:
                    await self._sleeper(delay)
                    now = self._monotonic()
            self._last_request[hostname] = now
