import json
import re
from typing import Any

import httpx
import pytest

from app.chat.web.tavily_discovery import TavilyWebSearchProvider


class FakeRunnable:
    def __init__(self, output: dict[str, Any]) -> None:
        self.output = output
        self.calls: list[Any] = []

    async def ainvoke(self, messages: Any) -> dict[str, Any]:
        self.calls.append(messages)
        return self.output


class FakePlanner:
    def __init__(self, output: dict[str, Any]) -> None:
        self.runnable = FakeRunnable(output)
        self.calls: list[tuple[type[Any], dict[str, Any]]] = []

    def with_structured_output(
        self,
        schema: type[Any],
        **options: Any,
    ) -> FakeRunnable:
        self.calls.append((schema, options))
        return self.runnable


@pytest.mark.asyncio
async def test_tavily_uses_one_deterministic_query_and_returns_candidates() -> None:
    planner = FakePlanner(
        {
            "should_search": True,
            "reason": "Current external evidence is material.",
            "queries": [
                "SNDK latest investor relations NAND demand",
                "SNDK SEC filing supply chain customers",
            ],
        }
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "request_id": "tavily-1",
                "results": [
                    {
                        "title": "SNDK outlook",
                        "url": "https://investor.sandisk.com/outlook",
                        "content": "Search snippet",
                        "score": 0.91,
                    }
                ],
            },
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TavilyWebSearchProvider(
            planner,
            client,
            api_key="tvly-test",
            model_id="deepseek-research",
            max_queries=3,
            max_results=5,
            search_depth="basic",
            structured_output_method="json_mode",
        )
        discovery = await provider.search(
            question="What is SNDK's latest demand outlook?",
            company_name="SanDisk Corporation",
            symbol="SNDK",
            internal_coverage="partial",
            locale="en-US",
            official_hosts=("investor.sandisk.com",),
        )

    assert planner.calls == []
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == "Bearer tvly-test"
    assert requests[0].url == "https://api.tavily.com/search"
    assert json.loads(requests[0].read()) == {
        "query": "SanDisk Corporation SNDK What is SNDK's latest demand outlook?",
        "search_depth": "basic",
        "max_results": 5,
        "topic": "finance",
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
        "include_domains": [
            "sec.gov",
            "nasdaq.com",
            "nyse.com",
            "cboe.com",
            "reuters.com",
            "ft.com",
            "wsj.com",
            "bloomberg.com",
            "finance.yahoo.com",
            "investor.sandisk.com",
        ],
    }
    assert discovery.provider_request_id == "tavily-1"
    assert [call.queries for call in discovery.calls] == [
        ["SanDisk Corporation SNDK What is SNDK's latest demand outlook?"]
    ]
    assert [call.ordinal for call in discovery.calls] == [0]
    assert discovery.calls[0].candidates[0].url == (
        "https://investor.sandisk.com/outlook"
    )
    assert discovery.calls[0].candidates[0].title == "SNDK outlook"


@pytest.mark.asyncio
async def test_tavily_searches_when_the_outer_router_requests_web_evidence() -> None:
    planner = FakePlanner(
        {
            "should_search": False,
            "reason": "Internal filing evidence is complete.",
            "queries": [],
        }
    )

    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"results": []}, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        discovery = await TavilyWebSearchProvider(
            planner,
            client,
            api_key="tvly-test",
            model_id="deepseek-research",
            structured_output_method="json_mode",
        ).search(
            question="Explain the 2025 revenue disclosed in the 10-K.",
            company_name="SanDisk Corporation",
            symbol="SNDK",
            internal_coverage="complete",
            locale="en-US",
        )

    assert planner.calls == []
    assert len(requests) == 1
    assert len(discovery.calls) == 1
    assert discovery.provider_request_id is None


@pytest.mark.asyncio
async def test_tavily_supports_free_keyless_search() -> None:
    planner = FakePlanner(
        {
            "should_search": True,
            "reason": "Current external evidence is material.",
            "queries": ["SNDK latest news"],
        }
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"request_id": "keyless-1", "results": []},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        discovery = await TavilyWebSearchProvider(
            planner,
            client,
            api_key=None,
            model_id="deepseek-research",
            structured_output_method="json_mode",
        ).search(
            question="What happened to SNDK today?",
            company_name="SanDisk Corporation",
            symbol="SNDK",
            internal_coverage="complete",
            locale="en-US",
        )

    assert requests[0].headers["X-Tavily-Access-Mode"] == "keyless"
    assert "Authorization" not in requests[0].headers
    assert discovery.provider_request_id == "keyless-1"


@pytest.mark.asyncio
async def test_tavily_translates_chinese_questions_into_english_queries() -> None:
    planner = FakePlanner({"should_search": True, "reason": "needed", "queries": []})
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"results": []}, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await TavilyWebSearchProvider(
            planner,
            client,
            api_key="tvly-test",
            model_id="deepseek-research",
        ).search(
            question="这家公司最近的营收、利润、产业链新闻和风险怎么样？",
            company_name="Apple Inc.",
            symbol="AAPL",
            internal_coverage="partial",
            locale="zh-CN",
        )

    query = json.loads(requests[0].read())["query"]
    assert "revenue" in query
    assert "profit" in query
    assert "supply chain" in query
    assert "recent" in query
    assert "news" in query
    assert re.search(r"[\u3400-\u9fff]", query) is None


@pytest.mark.asyncio
async def test_tavily_rejects_an_empty_deterministic_query() -> None:
    planner = FakePlanner(
        {
            "should_search": True,
            "reason": "Search requested without a query.",
            "queries": [],
        }
    )

    transport = httpx.MockTransport(lambda _: None)
    async with httpx.AsyncClient(transport=transport) as client:
        provider = TavilyWebSearchProvider(
            planner,
            client,
            api_key="tvly-test",
            model_id="deepseek-research",
            structured_output_method="json_mode",
        )
        with pytest.raises(ValueError, match="web search query is required"):
            await provider.search(
                question=" ",
                company_name=" ",
                symbol=" ",
                internal_coverage="complete",
                locale="en-US",
            )


@pytest.mark.asyncio
async def test_tavily_keeps_a_failed_search_call_empty() -> None:
    planner = FakePlanner(
        {
            "should_search": True,
            "reason": "Several current sources are material.",
            "queries": ["SNDK first", "SNDK failing", "SNDK third"],
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        discovery = await TavilyWebSearchProvider(
            planner,
            client,
            api_key="tvly-test",
            model_id="deepseek-research",
            structured_output_method="json_mode",
        ).search(
            question="What changed?",
            company_name="SanDisk Corporation",
            symbol="SNDK",
            internal_coverage="partial",
            locale="en-US",
        )

    assert [call.ordinal for call in discovery.calls] == [0]
    assert discovery.calls[0].candidates == []
    assert discovery.provider_request_id is None
