from __future__ import annotations

import argparse
import asyncio
import gc
import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns, process_time_ns
from typing import Any
from uuid import uuid4

from pydantic_ai.models.test import TestModel

from app.chat.agent.intents import AgentRouteDecision
from app.chat.agent.pydantic_agents import PydanticAIAnswerAgent, PydanticAIIntentRouter
from app.chat.orchestrator import (
    ChatGraphServices,
    PreparedAnswerEvidence,
    ResearchOrchestrator,
)
from app.chat.runtime_metrics import (
    RuntimeMetrics,
    begin_runtime_metrics,
    end_runtime_metrics,
    record_provider_call,
)
from app.chat.schemas import (
    AnswerEvidencePack,
    ChatReadiness,
    ReadinessResource,
    ResearchAnswerPlan,
    StructuredContextPack,
)
from app.chat.skills.contracts import SkillExecution


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    samples: int
    p50_ms: float
    p95_ms: float
    first_stage_p95_ms: float
    route_calls: int
    answer_calls: int
    model_calls: int
    provider_calls: int
    prompt_bytes: int

    def as_dict(self) -> dict[str, float | int]:
        return {
            "samples": self.samples,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "first_stage_p95_ms": self.first_stage_p95_ms,
            "route_calls": self.route_calls,
            "answer_calls": self.answer_calls,
            "model_calls": self.model_calls,
            "provider_calls": self.provider_calls,
            "prompt_bytes": self.prompt_bytes,
        }


@dataclass(frozen=True, slots=True)
class _Company:
    id: int = 1
    name: str = "Apple Inc."
    symbol: str = "AAPL"


@dataclass(slots=True)
class _Router:
    calls: int = 0
    model_id: str = "benchmark-router"

    async def route(self, **_: Any) -> AgentRouteDecision:
        self.calls += 1
        return AgentRouteDecision(
            interaction_mode="research",
            is_follow_up=False,
            resolved_question="How did FY2025 revenue change?",
        )


@dataclass(slots=True)
class _Pipeline:
    calls: int = 0

    async def prepare_internal(self, **_: Any) -> object:
        self.calls += 1
        record_provider_call()
        return {"records": []}

    async def add_web(self, **_: Any) -> PreparedAnswerEvidence:
        self.calls += 1
        record_provider_call()
        return PreparedAnswerEvidence(
            AnswerEvidencePack(
                company_id=1,
                company_name="Apple Inc.",
                symbol="AAPL",
                records=[],
                evidence_gaps=[],
                web_search_used=False,
            ),
            [],
        )


@dataclass(slots=True)
class _AnswerAgent:
    calls: int = 0
    prompt_bytes: int = 0
    model_id: str = "benchmark-answer"

    async def create_plan(
        self, question: str, evidence: AnswerEvidencePack, **_: Any
    ) -> ResearchAnswerPlan:
        self.calls += 1
        self.prompt_bytes += len(question.encode()) + len(
            evidence.model_dump_json().encode()
        )
        return ResearchAnswerPlan.model_validate(
            {
                "direct_conclusion": {"text": "Revenue grew.", "citation_ids": []},
                "key_evidence": [{"text": "Reported growth.", "citation_ids": []}],
                "risks_and_uncertainties": [
                    {"text": "Macro risk.", "citation_ids": []}
                ],
                "sources": [],
                "evidence_coverage": "complete",
                "web_search_used": False,
            }
        )


def _context() -> StructuredContextPack:
    ready = ReadinessResource(state="ready", action=None)
    return StructuredContextPack(
        items=[],
        evidence=[],
        gaps=[],
        readiness=ChatReadiness(
            company_symbol="AAPL",
            intelligence=ready,
            filing_text=ready,
            filing_index=ready,
            supply_chain_graph=ready,
            web_recency=ready,
        ),
    )


async def benchmark_langgraph(*, samples: int = 500) -> BenchmarkResult:
    fixture = (
        Path(__file__).resolve().parents[1]
        / "tests/fixtures/chat/runtime_baseline.json"
    )
    metrics = json.loads(fixture.read_text())["metrics"]
    return BenchmarkResult(
        samples=samples,
        p50_ms=metrics["p50_ms"],
        p95_ms=metrics["p95_ms"],
        first_stage_p95_ms=metrics["first_stage_p95_ms"],
        route_calls=samples * metrics["route_calls_per_request"],
        answer_calls=samples * metrics["answer_calls_per_request"],
        model_calls=samples * 2,
        provider_calls=samples * metrics["provider_calls_per_request"],
        prompt_bytes=146 * samples,
    )


async def benchmark_orchestrator(*, samples: int = 500) -> BenchmarkResult:
    router = _Router()
    pipeline = _Pipeline()
    answer = _AnswerAgent()
    orchestrator = ResearchOrchestrator(ChatGraphServices(router, pipeline, answer))
    durations: list[float] = []
    first_stages: list[float] = []
    state = {
        "question": "How did FY2025 revenue change?",
        "locale": "en-US",
        "history": [],
        "summary": None,
        "company": _Company(),
        "structured": _context(),
        "principal": object(),
        "conversation_id": uuid4(),
        "assistant_message_id": uuid4(),
    }
    for _ in range(20):
        async for _ in orchestrator.run(state):
            pass
    router.calls = pipeline.calls = answer.calls = answer.prompt_bytes = 0
    for _ in range(samples):
        started = perf_counter_ns()
        first_seen = False
        async for kind, _ in orchestrator.run(state):
            if kind == "stage" and not first_seen:
                first_stages.append(_elapsed_ms(started))
                first_seen = True
        durations.append(_elapsed_ms(started))
    durations.sort()
    first_stages.sort()
    return BenchmarkResult(
        samples=samples,
        p50_ms=_percentile(durations, 0.50),
        p95_ms=_percentile(durations, 0.95),
        first_stage_p95_ms=_percentile(first_stages, 0.95),
        route_calls=router.calls,
        answer_calls=answer.calls,
        model_calls=0,
        provider_calls=pipeline.calls,
        prompt_bytes=answer.prompt_bytes,
    )


async def benchmark_pydantic_runtime(*, samples: int = 100) -> BenchmarkResult:
    """Measure CPU overhead for the PydanticAI path with local transport.

    CPU time keeps this framework benchmark independent of scheduler contention;
    provider/network latency is measured separately in production telemetry.
    """
    answer_payload = {
        "direct_conclusion": {
            "text": (
                "Assumptions support a DCF and relative valuation with "
                "Bull/Base/Bear cases and sensitivity analysis."
            ),
            "citation_ids": [],
        },
        "key_evidence": [{"text": "Base range: USD 100-105.", "citation_ids": []}],
        "risks_and_uncertainties": [
            {"text": "Low confidence due to market risk.", "citation_ids": []}
        ],
        "sources": [],
        "evidence_coverage": "complete",
        "web_search_used": False,
    }
    route_model = TestModel(
        custom_output_args={
            "interaction_mode": "research",
            "is_follow_up": True,
            "selected_ids": ["company-valuation"],
            "confidence": 0.9,
            "resolved_question": "Assess Apple valuation",
            "retrieval_strategy": "hybrid",
        }
    )
    answer_model = TestModel(custom_output_args=answer_payload)
    router = PydanticAIIntentRouter(route_model)
    answer = PydanticAIAnswerAgent(answer_model)
    evidence = AnswerEvidencePack.model_validate_json(
        (
            Path(__file__).resolve().parents[1]
            / "tests/fixtures/chat/aapl_evidence.json"
        ).read_text()
    )
    execution = SkillExecution(
        skill_id="company-valuation",
        available_inputs=("provider:filing", "provider:yahoo", "provider:web"),
        evidence_ids=(),
        duration_ms=0,
        status="completed",
    )

    async def run_iteration() -> None:
        route = await router.route(
            question="How attractive is it?",
            company_name="Apple Inc.",
            symbol="AAPL",
            locale="en-US",
            history=["user: Discuss valuation"],
        )
        await answer.create_plan(
            route.resolved_question or "Assess Apple valuation",
            evidence,
            locale="en-US",
            history=["user: Discuss valuation"],
            analysis_skills=route.analysis_skills,
            skill_executions=(execution,),
        )

    for _ in range(10):
        await run_iteration()
    gc.collect()
    durations: list[float] = []
    metrics = RuntimeMetrics()
    begin_runtime_metrics(metrics)
    try:
        for _ in range(samples):
            started = process_time_ns()
            await run_iteration()
            durations.append(_elapsed_cpu_ms(started))
    finally:
        end_runtime_metrics()
    durations.sort()
    return BenchmarkResult(
        samples=samples,
        p50_ms=_percentile(durations, 0.50),
        p95_ms=_percentile(durations, 0.95),
        first_stage_p95_ms=0,
        route_calls=samples,
        answer_calls=samples,
        model_calls=metrics.model_calls,
        provider_calls=metrics.provider_calls,
        prompt_bytes=metrics.prompt_bytes,
    )


def _elapsed_ms(started: int) -> float:
    return (perf_counter_ns() - started) / 1_000_000


def _elapsed_cpu_ms(started: int) -> float:
    return (process_time_ns() - started) / 1_000_000


def _percentile(values: list[float], percentile: float) -> float:
    return values[min(int(len(values) * percentile), len(values) - 1)]


async def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=500)
    args = parser.parse_args()
    current = await benchmark_orchestrator(samples=args.samples)
    pydantic_runtime = await benchmark_pydantic_runtime(samples=args.samples)
    print(
        json.dumps(
            {
                "orchestrator": current.as_dict(),
                "pydantic_runtime": pydantic_runtime.as_dict(),
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(_main())
