from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Any, Protocol, TypedDict

from app.chat.intents import AgentRouteDecision
from app.chat.runtime_metrics import (
    RuntimeMetrics,
    begin_runtime_metrics,
    end_runtime_metrics,
)
from app.chat.schemas import (
    AnswerEvidencePack,
    ResearchAnswerPlan,
    StructuredContextPack,
)
from app.chat.skills.contracts import SkillExecution
from app.chat.web_trace import WebSearchTraceRecord

STAGE_ROUTE = "route"
STAGE_RETRIEVAL = "retrieval"
STAGE_WEB = "web"
STAGE_COMPOSE = "compose"


@dataclass(frozen=True, slots=True)
class PreparedAnswerEvidence:
    evidence: AnswerEvidencePack
    web_traces: list[WebSearchTraceRecord]
    skill_executions: tuple[SkillExecution, ...] = ()


class ContextProvider(Protocol):
    async def resolve(self, **kwargs: Any) -> StructuredContextPack: ...


class EvidencePipeline(Protocol):
    async def prepare_internal(self, **kwargs: Any) -> object: ...

    async def add_web(self, **kwargs: Any) -> PreparedAnswerEvidence: ...


class AnswerAgent(Protocol):
    model_id: str

    async def create_plan(
        self,
        question: str,
        evidence: AnswerEvidencePack,
        **kwargs: Any,
    ) -> ResearchAnswerPlan: ...


class IntentRouter(Protocol):
    model_id: str

    async def route(self, **kwargs: Any) -> AgentRouteDecision: ...


class ConversationSummarizer(Protocol):
    async def summarize(self, **kwargs: Any) -> str: ...


class ChatGraphState(TypedDict, total=False):
    question: str
    locale: str
    history: list[str]
    summary: str | None
    company: Any
    structured: StructuredContextPack
    principal: Any
    conversation_id: Any
    assistant_message_id: Any
    route: AgentRouteDecision
    resolved_question: str
    internal: object
    prepared: PreparedAnswerEvidence
    plan: ResearchAnswerPlan
    runtime_metrics: Any


@dataclass(frozen=True, slots=True)
class ChatGraphServices:
    intent_router: IntentRouter
    evidence_pipeline: EvidencePipeline
    answer_agent: AnswerAgent


class ResearchOrchestrator:
    """Small typed async pipeline for the company research runtime."""

    def __init__(self, services: ChatGraphServices) -> None:
        self._services = services

    async def run(
        self,
        initial: ChatGraphState,
    ) -> AsyncIterator[tuple[str, Any]]:
        metrics = RuntimeMetrics()
        begin_runtime_metrics(metrics)
        try:
            async for event in self._run(initial, metrics):
                yield event
        finally:
            end_runtime_metrics()

    async def _run(
        self,
        initial: ChatGraphState,
        metrics: RuntimeMetrics,
    ) -> AsyncIterator[tuple[str, Any]]:
        state: ChatGraphState = dict(initial)

        yield "stage", STAGE_ROUTE
        started = perf_counter_ns()
        company = state["company"]
        route = await self._services.intent_router.route(
            question=state["question"],
            company_name=company.name,
            symbol=company.symbol,
            locale=state["locale"],
            history=state["history"],
            summary=state["summary"],
        )
        metrics.stage_duration_ms[STAGE_ROUTE] = _elapsed_ms(started)
        state["route"] = route
        if route.interaction_mode != "research":
            state["runtime_metrics"] = metrics
            yield "final", state
            return
        if route.resolved_question is None:
            raise ValueError("research route requires resolved question")
        state["resolved_question"] = route.resolved_question

        yield "stage", STAGE_RETRIEVAL
        started = perf_counter_ns()
        structured = state["structured"]
        internal = await self._services.evidence_pipeline.prepare_internal(
            company=company,
            structured_context=structured,
            question=route.resolved_question,
            context_labels=[item.label for item in structured.items],
            history=state["history"],
            summary=state["summary"],
            locale=state["locale"],
            analysis_skills=route.analysis_skills,
            retrieval_strategy=route.retrieval_strategy,
        )
        metrics.provider_calls += 1
        metrics.stage_duration_ms[STAGE_RETRIEVAL] = _elapsed_ms(started)
        state["internal"] = internal

        yield "stage", STAGE_WEB
        started = perf_counter_ns()
        prepared = await self._services.evidence_pipeline.add_web(
            internal=internal,
            company=company,
            question=route.resolved_question,
            locale=state["locale"],
            principal=state["principal"],
            conversation_id=state["conversation_id"],
            assistant_message_id=state["assistant_message_id"],
        )
        metrics.provider_calls += 1
        metrics.stage_duration_ms[STAGE_WEB] = _elapsed_ms(started)
        state["prepared"] = prepared

        yield "stage", STAGE_COMPOSE
        started = perf_counter_ns()
        plan = await self._services.answer_agent.create_plan(
            route.resolved_question,
            prepared.evidence,
            locale=state["locale"],
            history=state["history"],
            analysis_skills=route.analysis_skills,
            skill_executions=prepared.skill_executions,
        )
        if metrics.prompt_bytes == 0:
            metrics.prompt_bytes = sum(
                len(record.source_text.encode())
                for record in prepared.evidence.records
            )
        metrics.stage_duration_ms[STAGE_COMPOSE] = _elapsed_ms(started)
        state["plan"] = plan
        state["runtime_metrics"] = metrics
        yield "final", state


def _elapsed_ms(started: int) -> float:
    return (perf_counter_ns() - started) / 1_000_000


__all__ = [
    "AnswerAgent",
    "ChatGraphServices",
    "ChatGraphState",
    "ContextProvider",
    "ConversationSummarizer",
    "EvidencePipeline",
    "IntentRouter",
    "PreparedAnswerEvidence",
    "ResearchOrchestrator",
    "RuntimeMetrics",
]
