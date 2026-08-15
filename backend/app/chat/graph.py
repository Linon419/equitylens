"""LangGraph orchestration for the company research chat agent.

The graph owns the LLM-facing pipeline only:

    route → retrieve → web → compose

Quota reservation, persistence, replay, citation binding, and streaming stay in
:mod:`app.chat.service`. Nodes call injected collaborators (Protocols below) so
the graph stays provider-agnostic and testable with deterministic fakes.

A non-research route (chit-chat, company overview) short-circuits to ``END``
after ``route``; the service renders those as plain answers.

Each node announces its stage through the LangGraph custom stream before doing
work, so the service can emit stage events and attribute failures to the stage
that raised — preserving the existing ``CHAT_*`` error-code mapping.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

from langgraph.config import get_stream_writer
from langgraph.errors import NodeCancelledError
from langgraph.graph import END, START, StateGraph

from app.chat.intents import AgentRouteDecision
from app.chat.schemas import (
    AnswerEvidencePack,
    ResearchAnswerPlan,
    StructuredContextPack,
)
from app.chat.web_trace import WebSearchTraceRecord

STAGE_ROUTE = "route"
STAGE_RETRIEVAL = "retrieval"
STAGE_WEB = "web"
STAGE_COMPOSE = "compose"


@dataclass(frozen=True, slots=True)
class PreparedAnswerEvidence:
    evidence: AnswerEvidencePack
    web_traces: list[WebSearchTraceRecord]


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
    """Working state threaded through the chat graph.

    Inputs are populated by the service before invocation; the remaining keys
    are filled in by nodes as the pipeline progresses.
    """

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


def _announce(stage: str) -> None:
    """Publish the stage marker on the custom stream, if one is attached."""
    try:
        writer = get_stream_writer()
    except RuntimeError:
        return
    if writer is not None:
        writer({"stage": stage})


@dataclass(frozen=True, slots=True)
class ChatGraphServices:
    intent_router: IntentRouter
    evidence_pipeline: EvidencePipeline
    answer_agent: AnswerAgent


def build_chat_graph(services: ChatGraphServices):
    """Compile the chat pipeline graph for the supplied collaborators."""

    async def route_intent(state: ChatGraphState) -> dict[str, Any]:
        _announce(STAGE_ROUTE)
        company = state["company"]
        route = await services.intent_router.route(
            question=state["question"],
            company_name=company.name,
            symbol=company.symbol,
            locale=state["locale"],
            history=state["history"],
            summary=state["summary"],
        )
        update: dict[str, Any] = {"route": route}
        if route.interaction_mode == "research":
            if route.resolved_question is None:
                raise ValueError("research route requires resolved question")
            update["resolved_question"] = route.resolved_question
        return update

    async def retrieve_evidence(state: ChatGraphState) -> dict[str, Any]:
        _announce(STAGE_RETRIEVAL)
        structured = state["structured"]
        internal = await services.evidence_pipeline.prepare_internal(
            company=state["company"],
            structured_context=structured,
            question=state["resolved_question"],
            context_labels=[item.label for item in structured.items],
            history=state["history"],
            summary=state["summary"],
            locale=state["locale"],
            analysis_skills=state["route"].analysis_skills,
            retrieval_strategy=state["route"].retrieval_strategy,
        )
        return {"internal": internal}

    async def search_web(state: ChatGraphState) -> dict[str, Any]:
        _announce(STAGE_WEB)
        prepared = await services.evidence_pipeline.add_web(
            internal=state["internal"],
            company=state["company"],
            question=state["resolved_question"],
            locale=state["locale"],
            principal=state["principal"],
            conversation_id=state["conversation_id"],
            assistant_message_id=state["assistant_message_id"],
        )
        return {"prepared": prepared}

    async def compose_answer(state: ChatGraphState) -> dict[str, Any]:
        _announce(STAGE_COMPOSE)
        plan = await services.answer_agent.create_plan(
            state["resolved_question"],
            state["prepared"].evidence,
            locale=state["locale"],
            history=state["history"],
            analysis_skills=state["route"].analysis_skills,
        )
        return {"plan": plan}

    def needs_research(state: ChatGraphState) -> str:
        return "research" if state["route"].interaction_mode == "research" else "plain"

    builder = StateGraph(ChatGraphState)
    builder.add_node(STAGE_ROUTE, route_intent)
    builder.add_node(STAGE_RETRIEVAL, retrieve_evidence)
    builder.add_node(STAGE_WEB, search_web)
    builder.add_node(STAGE_COMPOSE, compose_answer)

    builder.add_edge(START, STAGE_ROUTE)
    builder.add_conditional_edges(
        STAGE_ROUTE,
        needs_research,
        {"research": STAGE_RETRIEVAL, "plain": END},
    )
    builder.add_edge(STAGE_RETRIEVAL, STAGE_WEB)
    builder.add_edge(STAGE_WEB, STAGE_COMPOSE)
    builder.add_edge(STAGE_COMPOSE, END)
    return builder.compile()


async def run_chat_graph(
    graph: Any,
    state: ChatGraphState,
) -> AsyncIterator[tuple[str, Any]]:
    """Drive the chat graph, yielding ``("stage", name)`` then ``("final", state)``.

    LangGraph wraps a node's :class:`asyncio.CancelledError` in
    :class:`~langgraph.errors.NodeCancelledError`, which is a plain ``Exception``.
    Left alone that would defeat the caller's cancellation handling — quota
    refund and failed-message marking — so it is translated back here. Ordinary
    node exceptions propagate unchanged and keep their stage attribution.
    """
    stream = graph.astream(state, stream_mode=["custom", "values"])
    final: dict[str, Any] = {}
    try:
        async for mode, chunk in stream:
            if mode == "custom":
                yield "stage", chunk["stage"]
            else:
                final = chunk
    except NodeCancelledError as error:
        raise asyncio.CancelledError() from error
    finally:
        await stream.aclose()
    yield "final", final
