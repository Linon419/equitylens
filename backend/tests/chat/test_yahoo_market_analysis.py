from datetime import UTC, datetime

import pandas as pd
import pytest
from pydantic_ai.models.test import TestModel

from app.chat.agent.pydantic_agents import PydanticAIAnswerAgent
from app.chat.market.yahoo_market_analysis import YahooMarketAnalysisProvider
from app.chat.schemas import AnswerEvidencePack, ResearchAnswerPlan
from app.chat.skills.executor import DeterministicSkillExecutor
from app.models.company_model import Company

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)


class FakeTicker:
    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self.info = {
            "currentPrice": 110.0 if symbol == "AAPL" else 55.0,
            "previousClose": 108.0,
            "currency": "USD",
            "marketCap": 1_000_000_000,
            "sharesOutstanding": 10_000_000,
            "floatShares": 8_000_000,
            "bid": 109.9,
            "ask": 110.1,
            "navPrice": 100.0,
            "averageVolume": 1_000_000,
            "sector": "Technology",
            "industry": "Consumer Electronics",
            "totalCash": 100_000_000,
            "totalDebt": 50_000_000,
            "beta": 1.1,
            "freeCashflow": 80_000_000,
        }
        self.fast_info = {"lastPrice": self.info["currentPrice"]}
        self.income_stmt = pd.DataFrame(
            {
                pd.Timestamp("2025-09-30"): {
                    "Total Revenue": 500_000_000,
                    "Operating Income": 100_000_000,
                    "Net Income": 75_000_000,
                }
            }
        )
        self.cashflow = pd.DataFrame(
            {
                pd.Timestamp("2025-09-30"): {
                    "Free Cash Flow": 80_000_000,
                    "Operating Cash Flow": 95_000_000,
                    "Capital Expenditure": -15_000_000,
                }
            }
        )
        self.balance_sheet = pd.DataFrame()
        self.quarterly_income_stmt = pd.DataFrame()
        self.quarterly_cashflow = pd.DataFrame()
        self.calendar = {}
        self.earnings_estimate = pd.DataFrame()
        self.revenue_estimate = pd.DataFrame()
        self.earnings_history = pd.DataFrame()
        self.earnings_dates = pd.DataFrame()
        self.eps_trend = pd.DataFrame()
        self.eps_revisions = pd.DataFrame()
        self.growth_estimates = pd.DataFrame()
        self.recommendations_summary = pd.DataFrame()
        self.analyst_price_targets = {}
        self.options = ()
        self.news_reads = 0
        self._news = [
            {
                "content": {
                    "title": "Apple announces a new product update",
                    "summary": "Apple outlined new product capabilities.",
                    "pubDate": "2026-07-15T08:00:00Z",
                    "provider": {"displayName": "Reuters"},
                    "canonicalUrl": {
                        "url": "https://example.com/apple-product-update"
                    },
                }
            },
            {
                "title": "Apple supplier expands capacity",
                "publisher": "MarketWire",
                "providerPublishTime": 1_768_435_200,
                "link": "https://example.com/apple-supplier",
            },
        ]

    @property
    def news(self):
        self.news_reads += 1
        return self._news

    def history(self, **kwargs):
        del kwargs
        index = pd.date_range("2026-01-01", periods=80, freq="B", tz="UTC")
        start = 100.0 if self.symbol == "AAPL" else 50.0
        step = 1.0 if self.symbol == "AAPL" else 0.5
        return pd.DataFrame(
            {
                "Close": [start + index * step for index in range(80)],
                "Volume": [900_000 + index * 1_000 for index in range(80)],
            },
            index=index,
        )


@pytest.mark.asyncio
async def test_yahoo_provider_returns_skill_scoped_citable_evidence() -> None:
    provider = YahooMarketAnalysisProvider(FakeTicker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="Is AAPL liquid and is its ETF price above NAV?",
        skills=["stock-liquidity", "etf-premium"],
    )

    assert [record.candidate.source_id for record in records] == [
        "stock-liquidity:AAPL",
        "etf-premium:AAPL",
    ]
    assert all(record.company_id == 1 for record in records)
    assert all(record.candidate.source_kind == "financial" for record in records)
    assert all(
        record.candidate.source_url == "https://finance.yahoo.com/quote/AAPL"
        for record in records
    )
    assert '"average_daily_dollar_volume_20d"' in records[0].source_text
    assert '"premium_discount_percent":10.0' in records[1].source_text
    assert '"spread_percent"' in records[1].source_text
    assert records[0].candidate.excerpt.startswith(
        "AAPL stock liquidity snapshot from Yahoo Finance"
    )
    assert "Average daily dollar volume (20d):" in records[0].candidate.excerpt
    assert not records[0].candidate.excerpt.startswith("{")
    assert records[1].candidate.excerpt.endswith(
        "Premium/discount (%): 10; Bid-ask spread (%): 0.1818."
    )


@pytest.mark.asyncio
async def test_yahoo_valuation_excerpt_surfaces_key_metrics_without_raw_json() -> None:
    provider = YahooMarketAnalysisProvider(FakeTicker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="What is AAPL worth?",
        skills=["company-valuation"],
    )

    excerpt = records[0].candidate.excerpt
    assert "Current price: 110" in excerpt
    assert "Market cap: 1.00B" in excerpt
    assert "Free cash flow: 80.00M" in excerpt
    assert len(excerpt) < 500
    assert records[0].source_text.startswith("{")


@pytest.mark.asyncio
async def test_yahoo_general_payload_includes_recent_price_history() -> None:
    provider = YahooMarketAnalysisProvider(FakeTicker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="Where could AAPL's share price be next week?",
        skills=["yfinance-data"],
    )

    assert '"recent_price_history"' in records[0].source_text
    assert '"Close"' in records[0].source_text
    assert '"short_horizon_scenario"' in records[0].source_text
    assert '"bull_range"' in records[0].source_text


@pytest.mark.asyncio
async def test_yahoo_news_payload_normalizes_recent_headlines_on_demand() -> None:
    ticker = FakeTicker("AAPL")
    provider = YahooMarketAnalysisProvider(lambda _symbol: ticker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="苹果最近有什么新闻？",
        skills=["yfinance-data"],
    )

    payload = records[0].source_text
    assert ticker.news_reads == 1
    assert '"recent_news"' in payload
    assert '"publisher":"Reuters"' in payload
    assert '"published_at":"2026-07-15T08:00:00+00:00"' in payload
    assert '"url":"https://example.com/apple-product-update"' in payload
    assert "Latest headline: Apple announces a new product update" in (
        records[0].candidate.excerpt
    )


@pytest.mark.asyncio
async def test_yahoo_general_payload_avoids_news_request_for_price_questions() -> None:
    ticker = FakeTicker("AAPL")
    provider = YahooMarketAnalysisProvider(lambda _symbol: ticker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="What is the current AAPL stock price?",
        skills=["yfinance-data"],
    )

    assert ticker.news_reads == 0
    assert '"recent_news"' not in records[0].source_text


@pytest.mark.asyncio
async def test_yahoo_wrapped_payload_repairs_weak_short_horizon_answer() -> None:
    provider = YahooMarketAnalysisProvider(FakeTicker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")
    records = await provider.collect(
        company=company,
        question="预估一下下周的股价会是多少。",
        skills=["yfinance-data", "sepa-strategy"],
    )
    evidence = AnswerEvidencePack(
        company_id=1,
        company_name=company.name,
        symbol=company.symbol,
        records=records,
        evidence_gaps=[],
        web_search_used=False,
    )
    executions = DeterministicSkillExecutor().evaluate(
        ["yfinance-data", "sepa-strategy"], evidence
    )
    weak = ResearchAnswerPlan.model_validate(
        {
            "direct_conclusion": {"text": "无法准确预估下周股价。"},
            "key_evidence": [{"text": "当前股价为 110 美元。"}],
            "risks_and_uncertainties": [{"text": "短期预测具有不确定性。"}],
            "sources": [],
            "evidence_coverage": "partial",
            "web_search_used": False,
        }
    )
    agent = PydanticAIAnswerAgent(
        TestModel(custom_output_args=weak.model_dump(mode="json"))
    )

    result = await agent.create_plan(
        "预估一下下周的股价会是多少。",
        evidence,
        locale="zh-CN",
        analysis_skills=["yfinance-data", "sepa-strategy"],
        skill_executions=executions,
    )

    assert [execution.status for execution in executions] == [
        "completed",
        "completed",
    ]
    answer = " ".join(
        [result.direct_conclusion.text, *(point.text for point in result.key_evidence)]
    )
    assert all(label in answer for label in ("Bull range", "Base range", "Bear range"))
    assert "Ticker: AAPL" in answer
    assert "provider limitations" in answer
    assert "Trend conditions" in answer


@pytest.mark.asyncio
async def test_yahoo_provider_computes_pair_correlation_from_question_tickers() -> None:
    provider = YahooMarketAnalysisProvider(FakeTicker, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    records = await provider.collect(
        company=company,
        question="Compare the return correlation between AAPL and MSFT",
        skills=["stock-correlation"],
    )

    assert len(records) == 1
    assert '"comparison_symbol":"MSFT"' in records[0].source_text
    assert '"pearson_correlation":1.0' in records[0].source_text
    assert '"lookback":"1y daily adjusted closes"' in records[0].source_text


@pytest.mark.asyncio
async def test_yahoo_provider_caches_identical_requests_per_company() -> None:
    calls: list[str] = []

    def ticker_factory(symbol: str) -> FakeTicker:
        calls.append(symbol)
        return FakeTicker(symbol)

    provider = YahooMarketAnalysisProvider(ticker_factory, now=lambda: NOW)
    company = Company(id=1, symbol="AAPL", cik="0000320193", name="Apple Inc.")

    first = await provider.collect(
        company=company,
        question="What is AAPL worth?",
        skills=["company-valuation"],
    )
    second = await provider.collect(
        company=company,
        question="What is AAPL worth?",
        skills=["company-valuation"],
    )

    assert calls == ["AAPL"]
    assert second == first


@pytest.mark.asyncio
async def test_yahoo_provider_isolates_cache_entries_by_company_id() -> None:
    calls: list[str] = []

    def ticker_factory(symbol: str) -> FakeTicker:
        calls.append(symbol)
        return FakeTicker(symbol)

    provider = YahooMarketAnalysisProvider(ticker_factory, now=lambda: NOW)
    first_company = Company(
        id=1,
        symbol="AAPL",
        cik="0000320193",
        name="Apple Inc.",
    )
    second_company = first_company.model_copy(update={"id": 2})

    first = await provider.collect(
        company=first_company,
        question="What is AAPL worth?",
        skills=["company-valuation"],
    )
    second = await provider.collect(
        company=second_company,
        question="What is AAPL worth?",
        skills=["company-valuation"],
    )

    assert calls == ["AAPL", "AAPL"]
    assert first[0].company_id == 1
    assert second[0].company_id == 2
