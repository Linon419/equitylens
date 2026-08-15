"""Encode chat stream events as the Vercel AI SDK UI Message Stream protocol.

The frontend consumes this stream with `useChat` (`@ai-sdk/react`). Frames are
Server-Sent Events whose ``data`` field carries one JSON stream part:

- ``start``           — begins the assistant message (from the accepted event)
- ``data-accepted``   — message ids and quota snapshot
- ``data-stage``      — pipeline stage transitions for the readiness panel
- ``data-section``    — answer sections; reconciled by ``id`` with accumulated
                        text so the client renders the latest state per section
- ``data-citation``   — full citation payloads for the evidence drawer
- ``data-complete``   — final message, citations, coverage, and quota
- ``finish`` / ``error`` — protocol terminal parts (`errorText` carries the
                        domain error code; details ride in ``data-chat-error``)
- ``[DONE]``          — stream terminator

The response must include the ``x-vercel-ai-ui-message-stream: v1`` header.
Comment frames (``: heartbeat``) keep proxies from idling out the connection;
SSE parsers ignore them.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from app.chat.schemas import (
    AcceptedEvent,
    CitationPublic,
    CompleteEvent,
    ErrorEvent,
    SectionEvent,
    StageEvent,
)

AI_SDK_STREAM_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "x-vercel-ai-ui-message-stream": "v1",
}

EventKind = Literal[
    "accepted",
    "stage",
    "section",
    "citation",
    "complete",
    "error",
]
EventPayload = (
    AcceptedEvent
    | StageEvent
    | SectionEvent
    | CitationPublic
    | CompleteEvent
    | ErrorEvent
)

_EVENT_TYPES: dict[str, type[BaseModel]] = {
    "accepted": AcceptedEvent,
    "stage": StageEvent,
    "section": SectionEvent,
    "citation": CitationPublic,
    "complete": CompleteEvent,
    "error": ErrorEvent,
}

DONE_FRAME = "data: [DONE]\n\n"


@dataclass(frozen=True, slots=True)
class ChatStreamEvent:
    kind: EventKind
    payload: EventPayload


def _frame(part: dict) -> str:
    body = json.dumps(part, separators=(",", ":"), ensure_ascii=False)
    return f"data: {body}\n\n"


class AiSdkStreamEncoder:
    """Stateful translator from internal chat events to AI SDK stream parts."""

    def __init__(self) -> None:
        self._sections: dict[str, str] = {}

    def encode(self, event: ChatStreamEvent) -> list[str]:
        expected = _EVENT_TYPES.get(event.kind)
        if expected is None:
            raise ValueError("CHAT_STREAM_EVENT_INVALID")
        if not isinstance(event.payload, expected):
            raise ValueError("CHAT_STREAM_PAYLOAD_INVALID")
        payload = event.payload.model_dump(mode="json")
        if event.kind == "accepted":
            return [
                _frame(
                    {
                        "type": "start",
                        "messageId": payload["assistant_message_id"],
                    }
                ),
                _frame({"type": "data-accepted", "data": payload}),
            ]
        if event.kind == "stage":
            return [_frame({"type": "data-stage", "data": payload})]
        if event.kind == "section":
            section = payload["section"]
            accumulated = self._sections.get(section, "") + payload["delta"]
            self._sections[section] = accumulated
            return [
                _frame(
                    {
                        "type": "data-section",
                        "id": section,
                        "data": {"section": section, "text": accumulated},
                    }
                )
            ]
        if event.kind == "citation":
            return [_frame({"type": "data-citation", "data": payload})]
        if event.kind == "complete":
            return [
                _frame({"type": "data-complete", "data": payload}),
                _frame({"type": "finish"}),
            ]
        # error: structured details first, then the protocol error part so
        # useChat surfaces the failure state.
        return [
            _frame({"type": "data-chat-error", "data": payload}),
            _frame({"type": "error", "errorText": payload["code"]}),
        ]

    @staticmethod
    def done() -> str:
        return DONE_FRAME

    @staticmethod
    def heartbeat() -> str:
        return ": heartbeat\n\n"


async def encode_ai_sdk_stream(
    events: AsyncIterator[ChatStreamEvent],
    *,
    heartbeat_seconds: float = 15.0,
) -> AsyncIterator[str]:
    if heartbeat_seconds <= 0:
        raise ValueError("heartbeat_seconds must be positive")
    encoder = AiSdkStreamEncoder()
    iterator = events.__aiter__()
    pending = asyncio.create_task(anext(iterator))
    try:
        while True:
            done, _ = await asyncio.wait(
                {pending},
                timeout=heartbeat_seconds,
            )
            if not done:
                yield encoder.heartbeat()
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                break
            for frame in encoder.encode(event):
                yield frame
            pending = asyncio.create_task(anext(iterator))
        yield encoder.done()
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        close = getattr(iterator, "aclose", None)
        if close is not None:
            await close()
