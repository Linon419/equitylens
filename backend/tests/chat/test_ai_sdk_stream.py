import asyncio
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.chat.ai_sdk_stream import (
    AI_SDK_STREAM_HEADERS,
    AiSdkStreamEncoder,
    ChatStreamEvent,
    encode_ai_sdk_stream,
)
from app.chat.schemas import (
    AcceptedEvent,
    ChatQuotaStatus,
    CitationPublic,
    CompleteEvent,
    ErrorEvent,
    MessagePublic,
    SectionEvent,
    StageEvent,
)

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)


def accepted_event() -> AcceptedEvent:
    return AcceptedEvent(
        user_message_id=uuid4(),
        assistant_message_id=uuid4(),
        conversation_id=uuid4(),
        quota=ChatQuotaStatus(
            limit=2,
            used=1,
            remaining=1,
            resets_at=datetime(2026, 7, 16, tzinfo=UTC),
        ),
    )


def citation() -> CitationPublic:
    return CitationPublic(
        id=uuid4(),
        ordinal=0,
        source_kind="filing",
        source_id="item-1",
        title="Form 10-K",
        source_url="https://www.sec.gov/example",
        source_anchor="item-1",
        excerpt="Revenue evidence.",
        published_at=NOW,
        retrieved_at=NOW,
        source_tier="primary",
        verification="verified",
    )


def complete_event() -> CompleteEvent:
    accepted = accepted_event()
    source = citation()
    message = MessagePublic(
        id=accepted.assistant_message_id,
        conversation_id=accepted.conversation_id,
        reply_to_message_id=accepted.user_message_id,
        role="assistant",
        state="completed",
        content="Supported answer.",
        locale="en-US",
        evidence_coverage="complete",
        error_code=None,
        attempt_count=0,
        created_at=NOW,
        completed_at=NOW,
        citations=[source],
    )
    return CompleteEvent(
        message=message,
        citations=[source],
        evidence_coverage="complete",
        quota=accepted.quota,
    )


def parts(frames: list[str]) -> list[dict]:
    decoded = []
    for frame in frames:
        for line in frame.splitlines():
            if line.startswith("data: ") and line != "data: [DONE]":
                decoded.append(json.loads(line.removeprefix("data: ")))
    return decoded


def test_headers_declare_ui_message_stream_protocol() -> None:
    assert AI_SDK_STREAM_HEADERS == {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "x-vercel-ai-ui-message-stream": "v1",
    }


def test_accepted_maps_to_start_and_data_accepted() -> None:
    event = accepted_event()
    frames = AiSdkStreamEncoder().encode(ChatStreamEvent("accepted", event))
    decoded = parts(frames)

    assert decoded[0] == {
        "type": "start",
        "messageId": str(event.assistant_message_id),
    }
    assert decoded[1]["type"] == "data-accepted"
    assert decoded[1]["data"]["conversation_id"] == str(event.conversation_id)
    assert decoded[1]["data"]["quota"]["remaining"] == 1


def test_stage_maps_to_data_stage() -> None:
    frames = AiSdkStreamEncoder().encode(
        ChatStreamEvent(
            "stage",
            StageEvent(stage="retrieval", status_key="chat.stage.retrieval"),
        )
    )
    decoded = parts(frames)

    assert decoded == [
        {
            "type": "data-stage",
            "data": {"stage": "retrieval", "status_key": "chat.stage.retrieval"},
        }
    ]


def test_sections_accumulate_and_reconcile_by_id() -> None:
    encoder = AiSdkStreamEncoder()
    first = parts(
        encoder.encode(
            ChatStreamEvent(
                "section",
                SectionEvent(section="direct_conclusion", delta="Revenue "),
            )
        )
    )
    second = parts(
        encoder.encode(
            ChatStreamEvent(
                "section",
                SectionEvent(section="direct_conclusion", delta="grew."),
            )
        )
    )
    other = parts(
        encoder.encode(
            ChatStreamEvent(
                "section",
                SectionEvent(section="key_evidence", delta="10-K page 4."),
            )
        )
    )

    assert first[0]["id"] == "direct_conclusion"
    assert first[0]["data"]["text"] == "Revenue "
    assert second[0]["id"] == "direct_conclusion"
    assert second[0]["data"]["text"] == "Revenue grew."
    assert other[0]["id"] == "key_evidence"
    assert other[0]["data"]["text"] == "10-K page 4."


def test_citation_maps_to_data_citation() -> None:
    source = citation()
    decoded = parts(
        AiSdkStreamEncoder().encode(ChatStreamEvent("citation", source))
    )

    assert decoded[0]["type"] == "data-citation"
    assert decoded[0]["data"]["source_url"] == source.source_url
    assert decoded[0]["data"]["verification"] == "verified"


def test_complete_maps_to_data_complete_then_finish() -> None:
    decoded = parts(
        AiSdkStreamEncoder().encode(ChatStreamEvent("complete", complete_event()))
    )

    assert decoded[0]["type"] == "data-complete"
    assert decoded[0]["data"]["message"]["state"] == "completed"
    assert decoded[1] == {"type": "finish"}


def test_error_maps_to_data_chat_error_then_error() -> None:
    decoded = parts(
        AiSdkStreamEncoder().encode(
            ChatStreamEvent(
                "error",
                ErrorEvent(
                    code="CHAT_RETRIEVAL_FAILED",
                    retryable=True,
                    assistant_message_id=uuid4(),
                    quota=accepted_event().quota,
                ),
            )
        )
    )

    assert decoded[0]["type"] == "data-chat-error"
    assert decoded[0]["data"]["retryable"] is True
    assert decoded[1] == {"type": "error", "errorText": "CHAT_RETRIEVAL_FAILED"}


def test_encoder_rejects_unknown_kind_and_payload_mismatch() -> None:
    encoder = AiSdkStreamEncoder()
    with pytest.raises(ValueError, match="CHAT_STREAM_EVENT_INVALID"):
        encoder.encode(ChatStreamEvent("unknown", accepted_event()))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="CHAT_STREAM_PAYLOAD_INVALID"):
        encoder.encode(ChatStreamEvent("stage", accepted_event()))


def test_json_frames_are_single_line_and_unicode_safe() -> None:
    frames = AiSdkStreamEncoder().encode(
        ChatStreamEvent(
            "stage",
            StageEvent(stage="web", status_key="网页\n检索"),
        )
    )

    data_line = next(
        line for line in frames[0].splitlines() if line.startswith("data: ")
    )
    payload = json.loads(data_line.removeprefix("data: "))
    assert payload["data"] == {"stage": "web", "status_key": "网页\n检索"}
    assert "\\n" in data_line
    assert "网页" in data_line


@pytest.mark.asyncio
async def test_stream_terminates_with_done_marker() -> None:
    async def source():
        yield ChatStreamEvent(
            "stage",
            StageEvent(stage="compose", status_key="chat.stage.compose"),
        )

    chunks = [chunk async for chunk in encode_ai_sdk_stream(source())]

    assert chunks[-1] == "data: [DONE]\n\n"


@pytest.mark.asyncio
async def test_stream_emits_heartbeat_while_waiting_for_next_event() -> None:
    async def delayed_events():
        await asyncio.sleep(0.03)
        yield ChatStreamEvent(
            "stage",
            StageEvent(stage="compose", status_key="chat.stage.compose"),
        )

    chunks = [
        chunk
        async for chunk in encode_ai_sdk_stream(
            delayed_events(),
            heartbeat_seconds=0.01,
        )
    ]

    assert chunks[0] == ": heartbeat\n\n"
    assert any('"type":"data-stage"' in chunk for chunk in chunks)


@pytest.mark.asyncio
async def test_closing_encoded_stream_closes_source_iterator() -> None:
    closed = False

    async def source():
        nonlocal closed
        try:
            yield ChatStreamEvent(
                "stage",
                StageEvent(stage="retrieval", status_key="chat.stage.retrieval"),
            )
            await asyncio.Event().wait()
        finally:
            closed = True

    stream = encode_ai_sdk_stream(source())
    await anext(stream)
    await stream.aclose()

    assert closed is True
