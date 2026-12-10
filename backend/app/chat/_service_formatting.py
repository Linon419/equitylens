from pydantic import TypeAdapter, ValidationError

from app.chat.agent.answer_schemas import stored_response_kind
from app.chat.ai_sdk_stream import ChatStreamEvent
from app.chat.schemas import (
    CitationPublic,
    MessagePublic,
    ResearchAnswerPlan,
    SectionEvent,
    StoredAgentAnswer,
    StoredPlainAnswer,
    StoredResearchAnswer,
)
from app.core.errors import DomainError
from app.models.chat_model import ConversationMessage

STORED_ANSWER_ADAPTER = TypeAdapter(StoredAgentAnswer)
STAGE_CODES = {
    "route": "CHAT_INTENT_ROUTING_FAILED",
    "retrieval": "CHAT_RETRIEVAL_FAILED",
    "web": "CHAT_WEB_SEARCH_FAILED",
    "compose": "CHAT_ANSWER_GENERATION_FAILED",
    "verify": "CHAT_ANSWER_VERIFICATION_FAILED",
}


def section_events(
    plan: ResearchAnswerPlan,
    citations: list[CitationPublic],
) -> list[ChatStreamEvent]:
    sections = section_values(plan, citations)
    return [
        ChatStreamEvent("section", SectionEvent(section=name, delta=text))
        for name, text in sections
    ]


def render_content(
    plan: ResearchAnswerPlan,
    citations: list[CitationPublic],
    locale: str,
) -> str:
    headings = (
        ("结论", "关键证据", "风险与不确定性", "来源")
        if locale == "zh-CN"
        else ("Conclusion", "Key evidence", "Risks and uncertainties", "Sources")
    )
    values = [value for _, value in section_values(plan, citations)]
    return "\n\n".join(
        f"## {heading}\n\n{value}"
        for heading, value in zip(headings, values, strict=True)
    )


def section_values(
    plan: ResearchAnswerPlan,
    citations: list[CitationPublic],
) -> tuple[tuple[str, str], ...]:
    source_lines = [
        f"- [{citation.ordinal + 1}] {citation.title}" for citation in citations
    ]
    return (
        ("direct_conclusion", plan.direct_conclusion.text),
        ("key_evidence", point_list(plan.key_evidence)),
        ("risks_and_uncertainties", point_list(plan.risks_and_uncertainties)),
        ("sources", "\n".join(source_lines)),
    )


def point_list(points) -> str:
    return "\n".join(f"- {point.text}" for point in points)


def history_line(message: ConversationMessage) -> str:
    return f"{message.role}: {message.content}"


def public_message(
    message: ConversationMessage,
    citations: list[CitationPublic],
) -> MessagePublic:
    return MessagePublic(
        id=message.id,
        conversation_id=message.conversation_id,
        reply_to_message_id=message.reply_to_message_id,
        role=message.role,
        state=message.state,
        content=message.content,
        locale=message.locale,
        response_kind=message_response_kind(message),
        evidence_coverage=message.evidence_coverage,
        error_code=message.error_code,
        attempt_count=message.attempt_count,
        created_at=message.created_at,
        completed_at=message.completed_at,
        citations=citations,
    )


def error_code(error: Exception, stage: str) -> str:
    if isinstance(error, DomainError) and error.code.startswith("CHAT_"):
        return error.code
    return STAGE_CODES[stage]


def stored_answer(payload: dict) -> StoredResearchAnswer | StoredPlainAnswer:
    try:
        return STORED_ANSWER_ADAPTER.validate_python(payload)
    except ValidationError:
        return StoredResearchAnswer(
            is_follow_up=False,
            resolved_question="",
            answer=ResearchAnswerPlan.model_validate(payload),
        )


def message_response_kind(message: ConversationMessage):
    if message.role != "assistant" or message.answer_plan is None:
        return None
    return stored_response_kind(message.answer_plan)
