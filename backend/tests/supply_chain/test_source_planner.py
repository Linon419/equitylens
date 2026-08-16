import asyncio
from datetime import date

import pytest

from app.supply_chain.collector import SourceCollectionError
from app.supply_chain.schemas import (
    CompanyIdentity,
    OfficialSourceDocument,
    OfficialSourceMetadata,
)
from app.supply_chain.source_planner import (
    ALL_SOURCE_TYPES,
    select_deterministic_sources,
)

COMPANY = CompanyIdentity(
    company_id=1,
    symbol="AAPL",
    cik="0000320193",
    legal_name="Apple Inc.",
    exchange="Nasdaq",
    official_hosts=("apple.com", "sec.gov"),
)


def metadata(
    source_id: str,
    source_type: str,
    url: str,
    published_at: date | None,
) -> OfficialSourceMetadata:
    return OfficialSourceMetadata(
        source_id=source_id,
        source_key=f"source:{source_id}",
        source_type=source_type,
        publisher="Apple Inc.",
        title=source_id,
        canonical_url=url,
        published_at=published_at,
    )


def document(item: OfficialSourceMetadata) -> OfficialSourceDocument:
    return OfficialSourceDocument(
        **item.model_dump(),
        content_hash=(item.source_id.encode().hex() * 64)[:64],
        artifact_key=f"artifacts/{item.source_id}",
        content_type="text/plain",
        body_text=f"Official evidence for {item.source_id} is available here.",
    )


class FakeTools:
    def __init__(self, catalog, *, failures=()):
        self.catalog = catalog
        self.failures = set(failures)
        self.list_calls = 0
        self.fetch_calls: list[str] = []
        self.active_fetches = 0
        self.max_active_fetches = 0

    async def list_official_sources(self, *, company, query, source_types):
        self.list_calls += 1
        assert company == COMPANY
        assert source_types == ALL_SOURCE_TYPES
        return list(self.catalog)

    async def fetch_official_source(self, *, source_id):
        self.fetch_calls.append(source_id)
        self.active_fetches += 1
        self.max_active_fetches = max(self.max_active_fetches, self.active_fetches)
        try:
            await asyncio.sleep(0.01)
            if source_id in self.failures:
                raise SourceCollectionError("SOURCE_FETCH_UNAVAILABLE")
            return document(
                next(item for item in self.catalog if item.source_id == source_id)
            )
        finally:
            self.active_fetches -= 1

    def selected_documents(self, source_ids):
        raise AssertionError("planner fetches selected sources concurrently")


@pytest.mark.asyncio
async def test_planner_selects_stable_bounded_sources_and_fetches_concurrently():
    catalog = [
        metadata(
            "cached-filing:1",
            "sec_filing",
            "https://www.sec.gov/Archives/cached",
            date(2025, 10, 31),
        ),
        metadata(
            "sec-old",
            "sec_filing",
            "https://www.sec.gov/Archives/old",
            date(2024, 10, 31),
        ),
        metadata(
            "sec-new",
            "sec_filing",
            "https://www.sec.gov/Archives/new",
            date(2026, 1, 31),
        ),
        metadata(
            "annual-report",
            "annual_report",
            "https://www.apple.com/annual-report",
            date(2025, 9, 1),
        ),
        metadata(
            "ir-page",
            "ir_page",
            "https://www.apple.com/investor-relations",
            date(2026, 2, 1),
        ),
    ]
    tools = FakeTools(catalog)

    first = await select_deterministic_sources(company=COMPANY, tools=tools)
    second = await select_deterministic_sources(company=COMPANY, tools=tools)

    assert first.plan.selected_source_ids == [
        "cached-filing:1",
        "sec-new",
        "annual-report",
    ]
    assert second.plan.selected_source_ids == first.plan.selected_source_ids
    assert len(first.documents) == 3
    assert len({item.canonical_url for item in first.documents}) == 3
    assert tools.list_calls == 2
    assert tools.max_active_fetches == 3


@pytest.mark.asyncio
async def test_planner_keeps_successful_sources_when_optional_fetch_fails():
    catalog = [
        metadata(
            "cached-filing:1",
            "sec_filing",
            "https://www.sec.gov/Archives/cached",
            date(2025, 10, 31),
        ),
        metadata(
            "sec-new",
            "sec_filing",
            "https://www.sec.gov/Archives/new",
            date(2026, 1, 31),
        ),
        metadata(
            "annual-report",
            "annual_report",
            "https://www.apple.com/annual-report",
            date(2025, 9, 1),
        ),
    ]
    tools = FakeTools(catalog, failures={"annual-report"})

    result = await select_deterministic_sources(company=COMPANY, tools=tools)

    assert result.plan.selected_source_ids == ["cached-filing:1", "sec-new"]
    assert [item.source_id for item in result.documents] == [
        "cached-filing:1",
        "sec-new",
    ]


@pytest.mark.asyncio
async def test_planner_raises_empty_plan_when_all_sources_fail():
    catalog = [
        metadata(
            "cached-filing:1",
            "sec_filing",
            "https://www.sec.gov/Archives/cached",
            date(2025, 10, 31),
        ),
        metadata(
            "annual-report",
            "annual_report",
            "https://www.apple.com/annual-report",
            date(2025, 9, 1),
        ),
    ]

    with pytest.raises(SourceCollectionError, match="SOURCE_SELECTION_EMPTY"):
        await select_deterministic_sources(
            company=COMPANY,
            tools=FakeTools(catalog, failures={"cached-filing:1", "annual-report"}),
        )
