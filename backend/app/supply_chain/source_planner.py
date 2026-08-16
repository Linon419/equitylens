"""Deterministic source selection for the fast graph preview path."""

import asyncio
from dataclasses import dataclass

from app.supply_chain.collector import SourceCollectionError
from app.supply_chain.contracts import OfficialSourceTools
from app.supply_chain.schemas import (
    CompanyIdentity,
    OfficialSourceDocument,
    OfficialSourceMetadata,
    SourcePlan,
    SourceType,
)

ALL_SOURCE_TYPES: tuple[SourceType, ...] = (
    "sec_filing",
    "annual_report",
    "ir_page",
    "official_press_release",
)
_ISSUER_SOURCE_TYPES = frozenset(
    {"annual_report", "ir_page", "official_press_release"}
)


@dataclass(frozen=True)
class DeterministicSourceSelection:
    """Stable source-plan metadata and the successfully fetched documents."""

    plan: SourcePlan
    documents: list[OfficialSourceDocument]


class DeterministicSourcePlanner:
    """Select and fetch the smallest useful official source set."""

    async def select(
        self,
        *,
        company: CompanyIdentity,
        tools: OfficialSourceTools,
    ) -> DeterministicSourceSelection:
        catalog = await tools.list_official_sources(
            company=company,
            query=f"{company.legal_name} annual report suppliers customers",
            source_types=ALL_SOURCE_TYPES,
        )
        selected = _select_sources(catalog)
        if not selected:
            raise SourceCollectionError("SOURCE_SELECTION_EMPTY")

        results = await asyncio.gather(
            *(
                tools.fetch_official_source(source_id=item.source_id)
                for item in selected
            ),
            return_exceptions=True,
        )
        documents = [
            result
            for result in results
            if isinstance(result, OfficialSourceDocument)
        ]
        if not documents:
            raise SourceCollectionError("SOURCE_SELECTION_EMPTY")
        selected_ids = [document.source_id for document in documents]
        plan = SourcePlan(
            selected_source_ids=selected_ids,
            rationale_en=(
                "Use the cached annual filing, newest SEC annual filing, and "
                "one issuer annual-report or investor-relations source."
            ),
            relevant_sections=[
                "business",
                "suppliers",
                "customers",
                "manufacturing",
            ],
        )
        return DeterministicSourceSelection(plan=plan, documents=documents)


async def select_deterministic_sources(
    *,
    company: CompanyIdentity,
    tools: OfficialSourceTools,
) -> DeterministicSourceSelection:
    """Functional entry point used by the graph pipeline and unit tests."""

    return await DeterministicSourcePlanner().select(company=company, tools=tools)


def _select_sources(
    catalog: list[OfficialSourceMetadata],
) -> list[OfficialSourceMetadata]:
    unique: dict[str, OfficialSourceMetadata] = {}
    for source in catalog:
        unique.setdefault(source.canonical_url, source)
    candidates = list(unique.values())
    selected: list[OfficialSourceMetadata] = []

    cached = sorted(
        (
            source
            for source in candidates
            if source.source_type == "sec_filing"
            and source.source_id.startswith("cached-filing:")
        ),
        key=_stable_source_key,
    )
    if cached:
        selected.append(cached[0])

    sec = sorted(
        (
            source
            for source in candidates
            if source.source_type == "sec_filing"
            and source.canonical_url not in {item.canonical_url for item in selected}
        ),
        key=lambda source: (
            -(source.published_at.toordinal() if source.published_at else 0),
            source.source_id,
        ),
    )
    if sec:
        selected.append(sec[0])

    issuer = sorted(
        (
            source
            for source in candidates
            if source.source_type in _ISSUER_SOURCE_TYPES
            and source.canonical_url not in {item.canonical_url for item in selected}
        ),
        key=lambda source: (
            {"annual_report": 0, "ir_page": 1, "official_press_release": 2}[
                source.source_type
            ],
            -(source.published_at.toordinal() if source.published_at else 0),
            source.source_id,
        ),
    )
    if issuer:
        selected.append(issuer[0])

    return selected[:3]


def _stable_source_key(source: OfficialSourceMetadata) -> tuple[int, str]:
    return (
        -(source.published_at.toordinal() if source.published_at else 0),
        source.source_id,
    )


__all__ = [
    "ALL_SOURCE_TYPES",
    "DeterministicSourcePlanner",
    "DeterministicSourceSelection",
    "select_deterministic_sources",
]
