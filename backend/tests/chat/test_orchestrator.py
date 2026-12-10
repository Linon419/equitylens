import asyncio
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest

from app.chat.agent.intents import AgentRouteDecision
from app.chat.orchestrator import (
    ChatGraphServices,
    PreparedAnswerEvidence,
    ResearchOrchestrator,
    RuntimeMetrics,
)
from app.chat.runtime_metrics import record_provider_call
from app.chat.schemas import (
    AnswerEvidencePack,
    ChatReadiness,
    ReadinessResource,
    ResearchAnswerPlan,
    StructuredContextPack,
)


@dataclass
class FakeCompany:
    id: int = 1
    name: str = "Apple Inc."
    symbol: str = "AAPL"


def research_route() -> AgentRouteDecision:
    return AgentRouteDecision(
        interaction_mode="research",
        is_follow_up=False,
        resolved_question="How did FY2025 revenue change?",
    )


def plain_route() -> AgentRouteDecision:
    return AgentRouteDecision(
        interaction_mode="conversation",
        is_follow_up=False,
        response="Hello, ask me about the filing.",
    )


def _answer_plan() -> ResearchAnswerPlan:
    return ResearchAnswerPlan.model_validate(
        {
            "direct_conclusion": {"text": "Revenue grew.", "citation_ids": []},
            "key_evidence": [{"text": "Reported growth.", "citation_ids": []}],
            "risks_and_uncertainties": [{"text": "Macro risk.", "citation_ids": []}],
            "sources": [],
            "evidence_coverage": "complete",
            "web_search_used": False,
        }
    )


@dataclass
class FakeRouter:
    decision: AgentRouteDecision
    model_id: str = "fake-router"

    async def route(self, **_: Any) -> AgentRouteDecision:
        return self.decision


@dataclass
class FakePipeline:
    internal_error: BaseException | None = None
    web_error: BaseException | None = None

    async def prepare_internal(self, **_: Any) -> object:
        record_provider_call()
        if self.internal_error is not None:
            raise self.internal_error
        return {"records": []}

    async def add_web(self, **_: Any) -> PreparedAnswerEvidence:
        record_provider_call()
        if self.web_error is not None:
            raise self.web_error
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


@dataclass
class FakeAnswerAgent:
    model_id: str = "fake-answer"

    async def create_plan(self, *_: Any, **__: Any) -> ResearchAnswerPlan:
        return _answer_plan()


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


def initial_state():
    return {
        "question": "How did FY2025 revenue change?",
        "locale": "en-US",
        "history": [],
        "summary": None,
        "company": FakeCompany(),
        "structured": _context(),
        "principal": object(),
        "conversation_id": uuid4(),
        "assistant_message_id": uuid4(),
    }


def _orchestrator(*, route=None, pipeline=None):
    router = FakeRouter(route or research_route())
    pipe = pipeline or FakePipeline()
    agent = FakeAnswerAgent()
    return ResearchOrchestrator(ChatGraphServices(router, pipe, agent))


async def _drive(orchestrator):
    stages = []
    final = {}
    async for kind, value in orchestrator.run(initial_state()):
        if kind == "stage":
            stages.append(value)
        else:
            final = value
    return stages, final


@pytest.mark.asyncio
async def test_orchestrator_matches_research_stage_order_and_state() -> None:
    stages, final = await _drive(_orchestrator(route=research_route()))

    assert stages == ["route", "retrieval", "web", "compose"]
    assert final["plan"].direct_conclusion.text == "Revenue grew."
    assert isinstance(final["runtime_metrics"], RuntimeMetrics)
    assert final["runtime_metrics"].provider_calls == 2
    assert final["runtime_metrics"].model_calls == 0


@pytest.mark.asyncio
async def test_orchestrator_matches_plain_short_circuit() -> None:
    stages, final = await _drive(_orchestrator(route=plain_route()))

    assert stages == ["route"]
    assert final["route"].interaction_mode == "conversation"
    assert "plan" not in final


@pytest.mark.asyncio
async def test_orchestrator_preserves_original_failure_and_stage() -> None:
    orchestrator = _orchestrator(
        pipeline=FakePipeline(internal_error=RuntimeError("down"))
    )
    stages = []

    with pytest.raises(RuntimeError, match="down"):
        async for kind, value in orchestrator.run(initial_state()):
            if kind == "stage":
                stages.append(value)

    assert stages == ["route", "retrieval"]


@pytest.mark.asyncio
async def test_orchestrator_preserves_cancellation() -> None:
    orchestrator = _orchestrator(
        pipeline=FakePipeline(internal_error=asyncio.CancelledError())
    )

    with pytest.raises(asyncio.CancelledError):
        async for _ in orchestrator.run(initial_state()):
            pass
