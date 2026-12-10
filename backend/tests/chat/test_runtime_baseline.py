import json
from pathlib import Path

import pytest

from app.chat.agent.fallbacks import DeterministicCompanyRouter
from benchmarks.chat_runtime import (
    benchmark_langgraph,
    benchmark_orchestrator,
    benchmark_pydantic_runtime,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/chat"


@pytest.mark.asyncio
async def test_bilingual_golden_behavior_matrix() -> None:
    cases = json.loads((_FIXTURES / "golden_behavior.json").read_text())
    router = DeterministicCompanyRouter()

    for case in cases:
        route = await router.route(
            question=case["question"],
            company_name="Apple Inc.",
            symbol="AAPL",
            locale=case["locale"],
            history=[],
        )
        assert route.interaction_mode == case["mode"], case["question"]
        assert route.analysis_skills == case["skills"], case["question"]


@pytest.mark.asyncio
async def test_langgraph_baseline_has_measurable_performance_gates() -> None:
    result = await benchmark_langgraph(samples=100)

    assert result.p95_ms <= 10
    assert result.first_stage_p95_ms <= 50
    assert result.route_calls == 100
    assert result.answer_calls == 100
    assert result.model_calls == 200
    assert result.provider_calls == 200
    assert result.prompt_bytes > 0


@pytest.mark.asyncio
@pytest.mark.benchmark
async def test_orchestrator_meets_absolute_and_relative_performance_gates() -> None:
    legacy = await benchmark_langgraph(samples=200)
    current = await benchmark_orchestrator(samples=200)

    assert current.p95_ms <= 10
    assert current.first_stage_p95_ms <= 50
    assert current.p95_ms <= legacy.p95_ms * 1.05
    assert current.route_calls == legacy.route_calls
    assert current.answer_calls == legacy.answer_calls
    assert current.model_calls == 0
    assert current.provider_calls == legacy.provider_calls
    assert current.prompt_bytes == legacy.prompt_bytes


@pytest.mark.asyncio
@pytest.mark.benchmark
@pytest.mark.no_cover
async def test_real_pydantic_runtime_meets_local_performance_gates() -> None:
    current = await benchmark_pydantic_runtime(samples=50)

    assert current.p95_ms <= 25
    assert current.route_calls == 50
    assert current.answer_calls == 50
    assert current.model_calls == 100
    assert current.provider_calls == 0
    assert 1_000 < current.prompt_bytes / current.samples <= 32_000
