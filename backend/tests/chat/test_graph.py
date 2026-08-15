import asyncio
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import pytest

from app.chat.graph import (
    ChatGraphServices,
    ChatGraphState,
    PreparedAnswerEvidence,
    build_chat_graph,
    run_chat_graph,
)
from app.chat.intents import AgentRouteDecision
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


def empty_context() -> StructuredContextPack:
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


def answer_plan() -> ResearchAnswerPlan:
    return ResearchAnswerPlan.model_validate(
        {
            "direct_conclusion": {"text": "Revenue grew.", "citation_ids": []},
            "key_evidence": [
                {"text": "Filing states growth.", "citation_ids": []}
            ],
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
    calls: list[dict] = field(default_factory=list)

    async def route(self, **kwargs: Any) -> AgentRouteDecision:
        self.calls.append(kwargs)
        return self.decision


@dataclass
class FakePipeline:
    internal_error: BaseException | None = None
    web_error: BaseException | None = None
    calls: list[str] = field(default_factory=list)

    async def prepare_internal(self, **kwargs: Any) -> object:
        self.calls.append("prepare_internal")
        if self.internal_error is not None:
            raise self.internal_error
        return {"records": []}

    async def add_web(self, **kwargs: Any) -> PreparedAnswerEvidence:
        self.calls.append("add_web")
        if self.web_error is not None:
            raise self.web_error
        pack = AnswerEvidencePack(
            company_id=1,
            company_name="Apple Inc.",
            symbol="AAPL",
            records=[],
            evidence_gaps=[],
            web_search_used=False,
        )
        return PreparedAnswerEvidence(pack, [])


@dataclass
class FakeAnswerAgent:
    model_id: str = "fake-agent"
    calls: list[dict] = field(default_factory=list)

    async def create_plan(self, question, evidence, **kwargs) -> ResearchAnswerPlan:
        self.calls.append({"question": question, **kwargs})
        return answer_plan()


def harness(
    *,
    route: AgentRouteDecision | None = None,
    pipeline: FakePipeline | None = None,
):
    router = FakeRouter(route or research_route())
    pipe = pipeline or FakePipeline()
    agent = FakeAnswerAgent()
    graph = build_chat_graph(
        ChatGraphServices(
            intent_router=router,
            evidence_pipeline=pipe,
            answer_agent=agent,
        )
    )
    return graph, router, pipe, agent


def initial_state() -> ChatGraphState:
    return {
        "question": "How did FY2025 revenue change?",
        "locale": "en-US",
        "history": [],
        "summary": None,
        "company": FakeCompany(),
        "structured": empty_context(),
        "principal": object(),
        "conversation_id": uuid4(),
        "assistant_message_id": uuid4(),
    }


async def drive(graph, state) -> tuple[list[str], dict]:
    stages: list[str] = []
    final: dict = {}
    async for kind, value in run_chat_graph(graph, state):
        if kind == "stage":
            stages.append(value)
        else:
            final = value
    return stages, final


@pytest.mark.asyncio
async def test_research_route_runs_full_pipeline_in_order() -> None:
    graph, router, pipe, agent = harness()

    stages, final = await drive(graph, initial_state())

    assert stages == ["route", "retrieval", "web", "compose"]
    assert pipe.calls == ["prepare_internal", "add_web"]
    assert final["resolved_question"] == "How did FY2025 revenue change?"
    assert final["plan"].direct_conclusion.text == "Revenue grew."
    assert isinstance(final["prepared"], PreparedAnswerEvidence)
    assert router.calls[0]["symbol"] == "AAPL"
    assert agent.calls[0]["locale"] == "en-US"


@pytest.mark.asyncio
async def test_plain_route_short_circuits_before_retrieval() -> None:
    graph, _router, pipe, agent = harness(route=plain_route())

    stages, final = await drive(graph, initial_state())

    assert stages == ["route"]
    assert pipe.calls == []
    assert agent.calls == []
    assert final["route"].interaction_mode == "conversation"
    assert "plan" not in final


@pytest.mark.asyncio
async def test_node_failure_propagates_with_original_exception() -> None:
    class RetrievalBoom(RuntimeError):
        pass

    graph, *_ = harness(pipeline=FakePipeline(internal_error=RetrievalBoom("down")))

    stages: list[str] = []
    with pytest.raises(RetrievalBoom):
        async for kind, value in run_chat_graph(graph, initial_state()):
            if kind == "stage":
                stages.append(value)

    assert stages == ["route", "retrieval"]


@pytest.mark.asyncio
async def test_node_cancellation_surfaces_as_cancelled_error() -> None:
    """LangGraph wraps CancelledError; the driver must restore it so the
    service still refunds quota and marks the message failed."""
    graph, *_ = harness(
        pipeline=FakePipeline(internal_error=asyncio.CancelledError())
    )

    with pytest.raises(asyncio.CancelledError):
        async for _kind, _value in run_chat_graph(graph, initial_state()):
            pass


@pytest.mark.asyncio
async def test_web_stage_failure_reports_web_as_last_stage() -> None:
    graph, *_ = harness(pipeline=FakePipeline(web_error=RuntimeError("search down")))

    stages: list[str] = []
    with pytest.raises(RuntimeError, match="search down"):
        async for kind, value in run_chat_graph(graph, initial_state()):
            if kind == "stage":
                stages.append(value)

    assert stages[-1] == "web"
