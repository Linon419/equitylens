import asyncio
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.chat.evidence_pipeline import (
    CompanyResearchEvidencePipeline,
    DeterministicConversationSummarizer,
)
from app.chat.rag.retrieval import ChunkCandidate, FilingRetrievalResult
from app.chat.runtime_metrics import (
    RuntimeMetrics,
    begin_runtime_metrics,
    end_runtime_metrics,
)
from app.chat.schemas import (
    ApprovedEvidenceRecord,
    ChatReadiness,
    EvidenceCandidate,
    EvidenceGap,
    QueryRewrite,
    ReadinessResource,
    StructuredContextPack,
)
from app.chat.web.artifacts import StoredWebArtifact
from app.chat.web.web_search import SelectedWebPage, WebSearchResult
from app.models.company_model import Company
from app.models.research_model import Filing
from app.quota.identity import RequestPrincipal

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)


@dataclass
class FakeStructuredRepository:
    filing: Filing

    def latest_filing(self, company_id: int) -> Filing:
        assert company_id == self.filing.company_id
        return self.filing

    def filing_is_indexed(self, filing_id) -> bool:
        return filing_id == self.filing.id


@dataclass
class IncrementalStructuredRepository(FakeStructuredRepository):
    updates: list[Filing] = field(default_factory=list)

    def evidence_filings(self, company_id: int) -> list[Filing]:
        assert company_id == self.filing.company_id
        return [self.filing, *self.updates]

    def filing_is_indexed(self, filing_id) -> bool:
        return filing_id in {self.filing.id, *(filing.id for filing in self.updates)}


@dataclass
class FakeRetriever:
    chunk: ChunkCandidate
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def retrieve(self, request, **kwargs) -> FilingRetrievalResult:
        self.calls.append({"request": request, **kwargs})
        return FilingRetrievalResult(
            rewrite=QueryRewrite(
                filing_query_en="AAPL supply chain",
                display_query="AAPL supply chain",
                current_intent=False,
            ),
            chunks=[self.chunk],
            ranked_chunks=[],
        )


class FailingRetriever:
    async def retrieve(self, request, **kwargs) -> FilingRetrievalResult:
        del request, kwargs
        raise RuntimeError("embedding provider unavailable")


@dataclass
class FakeWebSearch:
    result: WebSearchResult
    calls: list[Any] = field(default_factory=list)

    async def search(self, request) -> WebSearchResult:
        self.calls.append(request)
        return self.result


@dataclass
class FakeMarketAnalysis:
    record: ApprovedEvidenceRecord
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def collect(self, **kwargs) -> list[ApprovedEvidenceRecord]:
        self.calls.append(kwargs)
        return [self.record]


@dataclass
class CoordinatedRetriever:
    own_started: asyncio.Event
    peer_started: asyncio.Event

    async def retrieve(self, request, **kwargs) -> FilingRetrievalResult:
        del request, kwargs
        self.own_started.set()
        await self.peer_started.wait()
        return FilingRetrievalResult(
            rewrite=QueryRewrite(
                filing_query_en="AAPL price",
                display_query="AAPL price",
                current_intent=True,
            ),
            chunks=[],
            ranked_chunks=[],
        )


@dataclass
class CoordinatedMarketAnalysis:
    own_started: asyncio.Event
    peer_started: asyncio.Event

    async def collect(self, **kwargs) -> list[ApprovedEvidenceRecord]:
        del kwargs
        self.own_started.set()
        await self.peer_started.wait()
        return []


def structured_pack() -> StructuredContextPack:
    ready = ReadinessResource(state="ready", action=None)
    candidate = EvidenceCandidate(
        evidence_id="graph:apple-tsmc",
        source_kind="graph",
        source_id="apple-tsmc",
        title="Apple supplier responsibility",
        source_url="https://www.apple.com/supplier-responsibility/",
        source_anchor="tsmc",
        excerpt="TSMC supplies advanced silicon manufacturing capacity used by Apple.",
        published_at=NOW,
        retrieved_at=NOW,
        source_tier="primary",
        verification="verified",
        attributes={},
    )
    return StructuredContextPack(
        items=[],
        evidence=[candidate],
        readiness=ChatReadiness(
            company_symbol="AAPL",
            intelligence=ready,
            filing_text=ready,
            filing_index=ready,
            supply_chain_graph=ready,
            web_recency=ReadinessResource(state="missing", action=None),
        ),
        gaps=[
            EvidenceGap(resource="market", code="MARKET_MISSING"),
            EvidenceGap(
                resource="supply_chain_graph",
                code="SUPPLY_CHAIN_GRAPH_MISSING",
                action="supply_chain_graph",
            ),
            EvidenceGap(resource="web_recency", code="WEB_RECENCY_MISSING"),
        ],
    )


@pytest.mark.asyncio
async def test_internal_provider_calls_start_concurrently() -> None:
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")
    filing = Filing(
        company_id=1,
        accession_number="0000320193-25-000079",
        form="10-K",
        fiscal_period="FY2025",
        filed_at=date(2025, 10, 31),
        report_date=date(2025, 9, 27),
        primary_document="aapl-20250927.htm",
        source_url="https://www.sec.gov/aapl-20250927.htm",
        retrieved_at=NOW,
    )
    market_started = asyncio.Event()
    filing_started = asyncio.Event()
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        CoordinatedRetriever(filing_started, market_started),
        FakeWebSearch(WebSearchResult(decision="not_needed")),
        CoordinatedMarketAnalysis(market_started, filing_started),
        now=lambda: NOW,
    )

    await asyncio.wait_for(
        pipeline.prepare_internal(
            company=company,
            structured_context=structured_pack(),
            question="Analyze AAPL liquidity",
            context_labels=[],
            history=[],
            summary=None,
            locale="en-US",
            analysis_skills=["stock-liquidity"],
        ),
        timeout=1,
    )

    assert market_started.is_set()
    assert filing_started.is_set()


@pytest.mark.asyncio
async def test_pipeline_combines_relevant_structured_filing_and_web_evidence() -> None:
    company = Company(
        id=1,
        symbol="AAPL",
        cik="0000320193",
        name="Apple Inc.",
    )
    filing = Filing(
        company_id=1,
        accession_number="0000320193-25-000079",
        form="20-F",
        fiscal_period="FY2025",
        filed_at=date(2025, 10, 31),
        report_date=date(2025, 9, 27),
        primary_document="aapl-20250927.htm",
        source_url="https://www.sec.gov/aapl-20250927.htm",
        retrieved_at=NOW,
    )
    chunk = ChunkCandidate(
        id=uuid4(),
        filing_id=filing.id,
        section_id=uuid4(),
        text="Apple depends on manufacturing partners for key components.",
        token_count=10,
        source_anchor="item-1",
        heading="Item 1",
        source_url=filing.source_url,
    )
    page = SelectedWebPage(
        result_id="result-1",
        url="https://www.ftc.gov/news/example",
        title="FTC update",
        body_text="The FTC published a current technology competition update.",
        source_tier="primary",
        published_at=NOW,
        retrieved_at=NOW,
        artifact=StoredWebArtifact("chat-web/page.gz", "a" * 64, "b" * 64),
    )
    retriever = FakeRetriever(chunk)
    market_candidate = EvidenceCandidate(
        evidence_id="financial:yahoo:stock-liquidity:AAPL",
        source_kind="financial",
        source_id="stock-liquidity:AAPL",
        title="AAPL Yahoo market analysis · stock-liquidity",
        source_url="https://finance.yahoo.com/quote/AAPL",
        source_anchor="stock-liquidity",
        excerpt="AAPL average daily dollar volume was calculated from Yahoo data.",
        published_at=None,
        retrieved_at=NOW,
        source_tier="trusted_secondary",
        verification="supporting",
        attributes={},
    )
    market = FakeMarketAnalysis(
        ApprovedEvidenceRecord(
            company_id=1,
            candidate=market_candidate,
            source_text=market_candidate.excerpt,
        )
    )
    web = FakeWebSearch(
        WebSearchResult(
            decision="agent_requested",
            selected_pages=[page],
            traces=[],
        )
    )
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        retriever,
        web,
        market,
        now=lambda: NOW,
    )
    question = "How does Apple's supply chain affect its business?"

    metrics = RuntimeMetrics()
    begin_runtime_metrics(metrics)
    try:
        internal = await pipeline.prepare_internal(
            company=company,
            structured_context=structured_pack(),
            question=question,
            context_labels=["TSMC"],
            history=["user: Earlier question"],
            summary="Earlier summary",
            locale="en-US",
            analysis_skills=["stock-liquidity"],
        )
        prepared = await pipeline.add_web(
            internal=internal,
            company=company,
            question=question,
            locale="en-US",
            principal=RequestPrincipal.guest("g" * 64, "i" * 64),
            conversation_id=uuid4(),
            assistant_message_id=uuid4(),
        )
    finally:
        end_runtime_metrics()

    assert [record.candidate.source_kind for record in internal.records] == [
        "graph",
        "financial",
        "filing",
    ]
    assert internal.evidence_gaps == ["SUPPLY_CHAIN_GRAPH_MISSING"]
    assert internal.records[-1].candidate.title.startswith("AAPL 20-F")
    assert retriever.calls[0]["request"].summary == "Earlier summary"
    assert market.calls[0]["skills"] == ["stock-liquidity"]
    assert web.calls[0].official_hosts == ("www.apple.com",)
    assert [record.candidate.source_kind for record in prepared.evidence.records] == [
        "graph",
        "financial",
        "filing",
        "web",
    ]
    assert (
        prepared.evidence.records[-1].candidate.attributes["artifact_sha256"]
        == "a" * 64
    )
    assert page.body_text.startswith(prepared.evidence.records[-1].candidate.excerpt)
    assert metrics.provider_calls == 3


@pytest.mark.asyncio
async def test_deterministic_summary_has_hard_character_bound() -> None:
    summarizer = DeterministicConversationSummarizer(max_chars=20)

    result = await summarizer.summarize(
        previous_summary="older summary",
        messages=["user: newest message"],
        locale="en-US",
    )

    assert len(result) <= 20
    assert result.endswith("newest message")


@pytest.mark.asyncio
async def test_pipeline_degrades_when_filing_retrieval_is_unavailable() -> None:
    company = Company(
        id=1,
        symbol="AAPL",
        cik="0000320193",
        name="Apple Inc.",
    )
    filing = Filing(
        company_id=1,
        accession_number="0000320193-25-000079",
        form="10-K",
        fiscal_period="FY2025",
        filed_at=date(2025, 10, 31),
        report_date=date(2025, 9, 27),
        primary_document="aapl-20250927.htm",
        source_url="https://www.sec.gov/aapl-20250927.htm",
        retrieved_at=NOW,
    )
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FailingRetriever(),
        FakeWebSearch(WebSearchResult(decision="not_needed")),
        now=lambda: NOW,
    )

    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question="AAPL 主要盈利靠什么？",
        context_labels=[],
        history=[],
        summary=None,
        locale="zh-CN",
        retrieval_strategy="targeted_search",
    )

    assert internal.coverage == "partial"
    assert [record.candidate.source_kind for record in internal.records] == ["graph"]
    assert internal.evidence_gaps == ["FILING_RETRIEVAL_UNAVAILABLE"]


@pytest.mark.asyncio
async def test_pipeline_skips_web_for_filing_supported_business_question() -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    web = FakeWebSearch(WebSearchResult(decision="agent_requested"))
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FakeRetriever(chunk),
        web,
        now=lambda: NOW,
    )
    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question="AAPL 主要盈利靠什么？",
        context_labels=[],
        history=[],
        summary=None,
        locale="zh-CN",
    )

    prepared = await pipeline.add_web(
        internal=internal,
        company=company,
        question="AAPL 主要盈利靠什么？",
        locale="zh-CN",
        principal=RequestPrincipal.guest("g" * 64, "i" * 64),
        conversation_id=uuid4(),
        assistant_message_id=uuid4(),
    )

    assert web.calls == []
    assert prepared.evidence.web_search_used is False


@pytest.mark.asyncio
async def test_pipeline_retrieves_annual_and_incremental_filings_together() -> None:
    company, annual, chunk, _section = retrieval_fixtures()
    quarterly = Filing(
        company_id=company.id,
        accession_number="0000320193-26-000001",
        form="10-Q",
        fiscal_period="Quarter ended 2026-03-31",
        filed_at=date(2026, 5, 1),
        report_date=date(2026, 3, 31),
        primary_document="aapl-20260331.htm",
        source_url="https://www.sec.gov/aapl-20260331.htm",
        retrieved_at=NOW,
    )
    quarterly_chunk = replace(
        chunk,
        filing_id=quarterly.id,
        heading="Item 2. Management discussion",
        source_url=quarterly.source_url,
    )
    retriever = FakeRetriever(quarterly_chunk)
    pipeline = CompanyResearchEvidencePipeline(
        IncrementalStructuredRepository(annual, [quarterly]),
        retriever,
        FakeWebSearch(WebSearchResult(decision="not_needed")),
        now=lambda: NOW,
    )

    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question="What changed in the latest quarter?",
        context_labels=[],
        history=[],
        summary=None,
        locale="en-US",
    )

    assert retriever.calls[0]["filing_ids"] == (annual.id, quarterly.id)
    assert internal.records[-1].candidate.title.startswith("AAPL 10-Q")


@pytest.mark.asyncio
async def test_pipeline_searches_web_for_next_week_price_scenario() -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    web = FakeWebSearch(WebSearchResult(decision="not_needed"))
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FakeRetriever(chunk),
        web,
        now=lambda: NOW,
    )
    question = "预估一下下周的股价会是多少。"
    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question=question,
        context_labels=[],
        history=[],
        summary=None,
        locale="zh-CN",
        analysis_skills=["yfinance-data", "sepa-strategy"],
    )

    prepared = await pipeline.add_web(
        internal=internal,
        company=company,
        question=question,
        locale="zh-CN",
        principal=RequestPrincipal.guest("g" * 64, "i" * 64),
        conversation_id=uuid4(),
        assistant_message_id=uuid4(),
    )

    assert len(web.calls) == 1
    assert prepared.evidence.web_search_used is False


@pytest.mark.asyncio
async def test_pipeline_skips_web_when_selected_skill_inputs_are_complete() -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    candidate = EvidenceCandidate(
        evidence_id="financial:yahoo:yfinance-data:AAPL",
        source_kind="financial",
        source_id="yfinance-data:AAPL",
        title="AAPL Yahoo market analysis · yfinance-data",
        source_url="https://finance.yahoo.com/quote/AAPL",
        source_anchor="yfinance-data",
        excerpt="AAPL current price: 200 USD.",
        published_at=None,
        retrieved_at=NOW,
        source_tier="trusted_secondary",
        verification="supporting",
        attributes={"provider": "yfinance", "analysis_skill": "yfinance-data"},
    )
    market = FakeMarketAnalysis(
        ApprovedEvidenceRecord(
            company_id=1,
            candidate=candidate,
            source_text=json.dumps(
                {
                    "provider": "Yahoo Finance via yfinance",
                    "retrieved_at": NOW.isoformat(),
                    "data": {"quote": {"currentPrice": 200, "currency": "USD"}},
                }
            ),
        )
    )
    web = FakeWebSearch(WebSearchResult(decision="agent_requested"))
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FakeRetriever(chunk),
        web,
        market,
        now=lambda: NOW,
    )
    question = "What is the current AAPL stock price?"

    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question=question,
        context_labels=[],
        history=[],
        summary=None,
        locale="en-US",
        analysis_skills=["yfinance-data"],
    )
    prepared = await pipeline.add_web(
        internal=internal,
        company=company,
        question=question,
        locale="en-US",
        principal=RequestPrincipal.guest("g" * 64, "i" * 64),
        conversation_id=uuid4(),
        assistant_message_id=uuid4(),
    )

    assert web.calls == []
    assert prepared.skill_executions[0].status == "completed"


@pytest.mark.asyncio
async def test_pipeline_skips_web_when_yahoo_news_is_fresh() -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    market = FakeMarketAnalysis(
        _yahoo_news_record(
            company_id=1,
            published_at="2026-07-15T08:00:00+00:00",
        )
    )
    web = FakeWebSearch(WebSearchResult(decision="agent_requested"))
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FakeRetriever(chunk),
        web,
        market,
        now=lambda: NOW,
    )
    question = "What is the latest AAPL news?"

    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question=question,
        context_labels=[],
        history=[],
        summary=None,
        locale="en-US",
        analysis_skills=["yfinance-data"],
    )
    prepared = await pipeline.add_web(
        internal=internal,
        company=company,
        question=question,
        locale="en-US",
        principal=RequestPrincipal.guest("g" * 64, "i" * 64),
        conversation_id=uuid4(),
        assistant_message_id=uuid4(),
    )

    assert web.calls == []
    assert prepared.evidence.web_search_used is False


@pytest.mark.asyncio
@pytest.mark.parametrize("published_at", [None, "2026-07-10T08:00:00+00:00"])
async def test_pipeline_searches_web_when_yahoo_news_is_missing_or_stale(
    published_at: str | None,
) -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    market = FakeMarketAnalysis(
        _yahoo_news_record(company_id=1, published_at=published_at)
    )
    web = FakeWebSearch(WebSearchResult(decision="not_needed"))
    pipeline = CompanyResearchEvidencePipeline(
        FakeStructuredRepository(filing),
        FakeRetriever(chunk),
        web,
        market,
        now=lambda: NOW,
    )
    question = "苹果最近有什么新闻？"

    internal = await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question=question,
        context_labels=[],
        history=[],
        summary=None,
        locale="zh-CN",
        analysis_skills=["yfinance-data"],
    )
    await pipeline.add_web(
        internal=internal,
        company=company,
        question=question,
        locale="zh-CN",
        principal=RequestPrincipal.guest("g" * 64, "i" * 64),
        conversation_id=uuid4(),
        assistant_message_id=uuid4(),
    )

    assert len(web.calls) == 1


def _yahoo_news_record(
    *,
    company_id: int,
    published_at: str | None,
) -> ApprovedEvidenceRecord:
    recent_news = []
    if published_at is not None:
        recent_news.append(
            {
                "title": "Apple product update",
                "publisher": "Reuters",
                "published_at": published_at,
                "url": "https://example.com/apple-update",
                "summary": "Apple announced an update.",
            }
        )
    candidate = EvidenceCandidate(
        evidence_id="financial:yahoo:yfinance-data:AAPL",
        source_kind="financial",
        source_id="yfinance-data:AAPL",
        title="AAPL Yahoo market analysis · yfinance-data",
        source_url="https://finance.yahoo.com/quote/AAPL",
        source_anchor="yfinance-data",
        excerpt="AAPL recent news from Yahoo Finance.",
        published_at=None,
        retrieved_at=NOW,
        source_tier="trusted_secondary",
        verification="supporting",
        attributes={"provider": "yfinance", "analysis_skill": "yfinance-data"},
    )
    return ApprovedEvidenceRecord(
        company_id=company_id,
        candidate=candidate,
        source_text=json.dumps(
            {
                "provider": "Yahoo Finance via yfinance",
                "retrieved_at": NOW.isoformat(),
                "data": {
                    "quote": {"currentPrice": 200, "currency": "USD"},
                    "recent_news": recent_news,
                },
            }
        ),
    )


@dataclass
class SectionAwareRepository(FakeStructuredRepository):
    """Repository fake that also serves whole filing sections."""

    sections: list[Any] = field(default_factory=list)
    section_calls: list[dict[str, Any]] = field(default_factory=list)

    def filing_sections(self, filing_id, *, headings=None, limit=4):
        self.section_calls.append(
            {"filing_id": filing_id, "headings": headings, "limit": limit}
        )
        return self.sections[:limit]


@dataclass
class FakeSection:
    id: Any
    heading: str
    source_anchor: str
    text: str


def retrieval_fixtures():
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")
    filing = Filing(
        company_id=1,
        accession_number="0000320193-25-000079",
        form="10-K",
        fiscal_period="FY2025",
        filed_at=date(2025, 10, 31),
        report_date=date(2025, 9, 27),
        primary_document="aapl-20250927.htm",
        source_url="https://www.sec.gov/aapl-20250927.htm",
        retrieved_at=NOW,
    )
    chunk = ChunkCandidate(
        id=uuid4(),
        filing_id=filing.id,
        section_id=uuid4(),
        text="Apple depends on manufacturing partners for key components.",
        token_count=10,
        source_anchor="item-1",
        heading="Item 1",
        source_url=filing.source_url,
    )
    section = FakeSection(
        id=uuid4(),
        heading="Item 1A. Risk Factors",
        source_anchor="item-1a",
        text="Supply concentration and macroeconomic conditions may affect results.",
    )
    return company, filing, chunk, section


def build_pipeline(repository, retriever):
    return CompanyResearchEvidencePipeline(
        repository,
        retriever,
        FakeWebSearch(
            WebSearchResult(
                decision="not_needed",
                selected_pages=[],
                traces=[],
                evidence_gap=None,
            )
        ),
        now=lambda: NOW,
    )


async def run_internal(pipeline, company, *, strategy, question="Summarize the risks"):
    return await pipeline.prepare_internal(
        company=company,
        structured_context=structured_pack(),
        question=question,
        context_labels=[],
        history=[],
        summary=None,
        locale="en-US",
        retrieval_strategy=strategy,
    )


@pytest.mark.asyncio
async def test_section_read_strategy_reads_sections_instead_of_searching() -> None:
    company, filing, chunk, section = retrieval_fixtures()
    repository = SectionAwareRepository(filing=filing, sections=[section])
    retriever = FakeRetriever(chunk)
    pipeline = build_pipeline(repository, retriever)

    internal = await run_internal(pipeline, company, strategy="section_read")

    assert retriever.calls == []
    assert repository.section_calls[0]["headings"] == ["risk factor"]
    section_records = [
        record
        for record in internal.records
        if record.candidate.evidence_id.startswith("filing-section:")
    ]
    assert len(section_records) == 1
    assert section_records[0].candidate.source_anchor == "item-1a"
    assert section_records[0].source_text == section.text
    assert section_records[0].candidate.attributes["retrieval"] == "section_read"


@pytest.mark.asyncio
async def test_hybrid_strategy_combines_search_and_section_reads() -> None:
    company, filing, chunk, section = retrieval_fixtures()
    repository = SectionAwareRepository(filing=filing, sections=[section])
    pipeline = build_pipeline(repository, FakeRetriever(chunk))

    internal = await run_internal(pipeline, company, strategy="hybrid")

    kinds = {record.candidate.evidence_id.split(":")[0] for record in internal.records}
    assert "filing" in kinds
    assert "filing-section" in kinds


@pytest.mark.asyncio
async def test_targeted_search_is_the_default_and_skips_section_reads() -> None:
    company, filing, chunk, section = retrieval_fixtures()
    repository = SectionAwareRepository(filing=filing, sections=[section])
    retriever = FakeRetriever(chunk)
    pipeline = build_pipeline(repository, retriever)

    internal = await run_internal(pipeline, company, strategy="targeted_search")

    assert len(retriever.calls) == 1
    assert repository.section_calls == []
    assert not any(
        record.candidate.evidence_id.startswith("filing-section:")
        for record in internal.records
    )


@pytest.mark.asyncio
async def test_filing_excerpt_centers_on_question_terms_and_stays_bounded() -> None:
    company, filing, chunk, section = retrieval_fixtures()
    chunk = replace(
        chunk,
        text=(
            "Geographic revenue table "
            + "261.9 19.3 246.7 14.0 South Korea 32.4 2.0 75.2 5.5 " * 8
            + "Asia-Pacific represented 60.9% of total net revenue for the period. "
            + "Additional filing commentary followed the table. " * 8
        ),
    )
    repository = SectionAwareRepository(filing=filing, sections=[section])
    pipeline = build_pipeline(repository, FakeRetriever(chunk))

    internal = await run_internal(
        pipeline,
        company,
        strategy="targeted_search",
        question="How much total net revenue came from Asia-Pacific?",
    )

    excerpt = next(
        record.candidate.excerpt
        for record in internal.records
        if record.candidate.evidence_id.startswith("filing:")
    )
    assert "Asia-Pacific represented 60.9%" in excerpt
    assert len(excerpt) <= 600


@pytest.mark.asyncio
async def test_filing_excerpt_matches_chinese_question_terms() -> None:
    company, filing, chunk, section = retrieval_fixtures()
    chunk = replace(
        chunk,
        text=(
            "其他地区数据与历史期间比较。" * 80
            + "亚太地区占本期总营收的百分之六十点九。"
            + "管理层随后讨论了地区需求变化。" * 30
        ),
    )
    repository = SectionAwareRepository(filing=filing, sections=[section])
    pipeline = build_pipeline(repository, FakeRetriever(chunk))

    internal = await run_internal(
        pipeline,
        company,
        strategy="targeted_search",
        question="亚太地区营收占比是多少？",
    )

    excerpt = next(
        record.candidate.excerpt
        for record in internal.records
        if record.candidate.evidence_id.startswith("filing:")
    )
    assert "亚太地区占本期总营收" in excerpt
    assert len(excerpt) <= 600


@pytest.mark.asyncio
async def test_section_read_without_sections_reports_gap() -> None:
    company, filing, chunk, _section = retrieval_fixtures()
    repository = SectionAwareRepository(filing=filing, sections=[])
    pipeline = build_pipeline(repository, FakeRetriever(chunk))

    internal = await run_internal(pipeline, company, strategy="section_read")

    assert "FILING_SECTION_TEXT_MISSING" in internal.evidence_gaps
