from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from app.core import ai_clients
from app.core.ai_clients import (
    AIMessage,
    HumanMessage,
    OpenAIChatClient,
    OpenAIEmbeddingClient,
    SystemMessage,
    ToolMessage,
)
from app.core.config import ThinkingEffort, ThinkingMode


@pytest.fixture
def recording_clients(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    recorded: dict[str, dict[str, Any]] = {}

    def record(name: str):
        def constructor(**kwargs: Any) -> object:
            recorded[name] = kwargs
            return object()

        return constructor

    monkeypatch.setattr(ai_clients, "OpenAIChatClient", record("chat"))
    monkeypatch.setattr(ai_clients, "OpenAIEmbeddingClient", record("embeddings"))
    monkeypatch.setattr(ai_clients, "AsyncOpenAI", record("responses"))
    monkeypatch.setattr(
        ai_clients,
        "settings",
        SimpleNamespace(
            LLM_API_KEY_VALUE="deepseek-key",
            LLM_BASE_URL_VALUE="https://api.deepseek.com",
            LLM_ORGANIZATION=None,
            LLM_THINKING=ThinkingMode.DISABLED,
            LLM_THINKING_EFFORT=ThinkingEffort.HIGH,
            OPENAI_API_KEY="openai-key",
            OPENAI_BASE_URL="https://api.openai.com/v1",
            OPENAI_ORGANIZATION="openai-organization",
            CHAT_EMBEDDING_API_KEY_VALUE="openai-key",
            CHAT_EMBEDDING_BASE_URL_VALUE="https://api.openai.com/v1",
            CHAT_EMBEDDING_ORGANIZATION_VALUE="openai-organization",
        ),
    )
    return recorded


def test_chat_model_uses_the_configured_llm_endpoint(
    recording_clients: dict[str, dict[str, Any]],
) -> None:
    ai_clients.create_chat_model(model="deepseek-chat", temperature=0)

    assert recording_clients["chat"] == {
        "api_key": "deepseek-key",
        "base_url": "https://api.deepseek.com",
        "organization": None,
        "model": "deepseek-chat",
        "temperature": 0,
    }


def test_fast_chat_model_disables_thinking_for_deepseek_v4(
    recording_clients: dict[str, dict[str, Any]],
) -> None:
    ai_clients.create_fast_chat_model(
        model="deepseek-v4-flash",
        temperature=0,
    )

    assert recording_clients["chat"] == {
        "api_key": "deepseek-key",
        "base_url": "https://api.deepseek.com",
        "organization": None,
        "model": "deepseek-v4-flash",
        "temperature": 0,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def test_fast_chat_model_handles_missing_base_url_without_crashing(
    recording_clients: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ai_clients,
        "settings",
        SimpleNamespace(
            LLM_API_KEY_VALUE="openai-key",
            LLM_BASE_URL_VALUE=None,
            LLM_ORGANIZATION=None,
            LLM_THINKING=ThinkingMode.DISABLED,
            LLM_THINKING_EFFORT=ThinkingEffort.HIGH,
        ),
    )

    ai_clients.create_fast_chat_model(model="deepseek-v4-flash", temperature=0)

    assert "extra_body" not in recording_clients["chat"]


def test_fast_chat_model_sends_effort_when_thinking_enabled(
    recording_clients: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enabled_settings = SimpleNamespace(
        LLM_API_KEY_VALUE="deepseek-key",
        LLM_BASE_URL_VALUE="https://api.deepseek.com",
        LLM_ORGANIZATION=None,
        LLM_THINKING=ThinkingMode.ENABLED,
        LLM_THINKING_EFFORT=ThinkingEffort.LOW,
    )
    monkeypatch.setattr(ai_clients, "settings", enabled_settings)

    ai_clients.create_fast_chat_model(
        model="deepseek-v4-flash",
        temperature=0,
    )

    assert recording_clients["chat"] == {
        "api_key": "deepseek-key",
        "base_url": "https://api.deepseek.com",
        "organization": None,
        "model": "deepseek-v4-flash",
        "temperature": 0,
        "extra_body": {"reasoning": {"effort": "low"}},
    }


def test_fast_chat_model_effort_none_disables_thinking(
    recording_clients: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enabled_settings = SimpleNamespace(
        LLM_API_KEY_VALUE="deepseek-key",
        LLM_BASE_URL_VALUE="https://api.deepseek.com",
        LLM_ORGANIZATION=None,
        LLM_THINKING=ThinkingMode.ENABLED,
        LLM_THINKING_EFFORT=ThinkingEffort.NONE,
    )
    monkeypatch.setattr(ai_clients, "settings", enabled_settings)

    ai_clients.create_fast_chat_model(
        model="deepseek-v4-flash",
        temperature=0,
    )

    assert recording_clients["chat"] == {
        "api_key": "deepseek-key",
        "base_url": "https://api.deepseek.com",
        "organization": None,
        "model": "deepseek-v4-flash",
        "temperature": 0,
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def test_embeddings_keep_the_openai_endpoint(
    recording_clients: dict[str, dict[str, Any]],
) -> None:
    ai_clients.create_embedding_model(model="text-embedding-3-small")

    assert recording_clients["embeddings"] == {
        "api_key": "openai-key",
        "base_url": "https://api.openai.com/v1",
        "organization": "openai-organization",
        "model": "text-embedding-3-small",
    }


def test_nvidia_embeddings_pass_dimensions_directly(
    recording_clients: dict[str, dict[str, Any]],
) -> None:
    ai_clients.create_embedding_model(
        model="nvidia/nemotron-3-embed-1b",
        dimensions=2_048,
    )

    assert recording_clients["embeddings"] == {
        "api_key": "openai-key",
        "base_url": "https://api.openai.com/v1",
        "organization": "openai-organization",
        "model": "nvidia/nemotron-3-embed-1b",
        "dimensions": 2_048,
    }


def test_embeddings_use_the_dedicated_endpoint_override(
    recording_clients: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ai_clients,
        "settings",
        SimpleNamespace(
            CHAT_EMBEDDING_API_KEY_VALUE="embedding-key",
            CHAT_EMBEDDING_BASE_URL_VALUE="https://embedding.example/v1",
            CHAT_EMBEDDING_ORGANIZATION_VALUE=None,
        ),
    )

    ai_clients.create_embedding_model(model="nvidia/nemotron-3-embed-1b")

    assert recording_clients["embeddings"] == {
        "api_key": "embedding-key",
        "base_url": "https://embedding.example/v1",
        "organization": None,
        "model": "nvidia/nemotron-3-embed-1b",
    }


def test_responses_client_keeps_the_openai_endpoint(
    recording_clients: dict[str, dict[str, Any]],
) -> None:
    ai_clients.create_responses_client()

    assert recording_clients["responses"] == {
        "api_key": "openai-key",
        "base_url": "https://api.openai.com/v1",
        "organization": "openai-organization",
    }


class _SampleTool(BaseModel):
    """Fetch a filing."""

    query: str
    limit: int = 3


class _SampleOutput(BaseModel):
    summary: str
    score: int


def _fake_completion(
    *,
    content: str | None = None,
    tool_calls: list[Any] | None = None,
    reasoning_content: str | None = None,
    finish_reason: str = "stop",
) -> Any:
    return SimpleNamespace(
        id="chatcmpl-test",
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(
                    content=content,
                    tool_calls=tool_calls,
                    reasoning_content=reasoning_content,
                ),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=34),
    )


class _FakeAsyncOpenAI:
    def __init__(self, responses: list[Any]) -> None:
        self.chat_calls: list[dict[str, Any]] = []
        self.embedding_calls: list[dict[str, Any]] = []
        self._responses = list(responses)
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create_chat)
        )
        self.embeddings = SimpleNamespace(create=self._create_embeddings)

    async def _create_chat(self, **kwargs: Any) -> Any:
        self.chat_calls.append(kwargs)
        return self._responses.pop(0)

    async def _create_embeddings(self, **kwargs: Any) -> Any:
        self.embedding_calls.append(kwargs)
        return self._responses.pop(0)


@pytest.mark.asyncio
async def test_native_chat_client_supports_bind_tools_and_reasoning_roundtrip() -> None:
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(
            name="_SampleTool",
            arguments='{"query": "10-K", "limit": 2}',
        ),
    )
    fake_sdk = _FakeAsyncOpenAI(
        [
            _fake_completion(
                content="",
                tool_calls=[tool_call],
                reasoning_content="need filing",
                finish_reason="tool_calls",
            ),
            _fake_completion(content="done"),
        ]
    )
    client = OpenAIChatClient(
        model="deepseek-v4-flash",
        temperature=0,
        max_tokens=512,
        extra_body={"thinking": {"type": "disabled"}},
        client=fake_sdk,  # type: ignore[arg-type]
    )

    bound = client.bind_tools([_SampleTool], strict=True, parallel_tool_calls=False)
    first = await bound.ainvoke(
        [SystemMessage("sys"), HumanMessage("find filing")]
    )
    assert first.tool_calls == [
        {
            "id": "call_1",
            "name": "_SampleTool",
            "args": {"query": "10-K", "limit": 2},
            "type": "tool_call",
        }
    ]
    assert first.reasoning_content == "need filing"
    assert first.response_metadata == {
        "id": "chatcmpl-test",
        "finish_reason": "tool_calls",
    }
    assert first.usage_metadata == {"input_tokens": 12, "output_tokens": 34}
    assert fake_sdk.chat_calls[0]["parallel_tool_calls"] is False
    assert fake_sdk.chat_calls[0]["tools"][0]["function"]["strict"] is True
    limit_schema = fake_sdk.chat_calls[0]["tools"][0]["function"]["parameters"][
        "properties"
    ]["limit"]
    assert "default" not in limit_schema

    second = await bound.ainvoke(
        [
            SystemMessage("sys"),
            HumanMessage("find filing"),
            first,
            ToolMessage(content='{"ok": true}', tool_call_id="call_1"),
        ]
    )
    assert second.content == "done"
    assistant_sent = fake_sdk.chat_calls[1]["messages"][2]
    assert assistant_sent["reasoning_content"] == "need filing"
    assert assistant_sent["tool_calls"][0]["id"] == "call_1"
    assert fake_sdk.chat_calls[1]["messages"][3] == {
        "role": "tool",
        "content": '{"ok": true}',
        "tool_call_id": "call_1",
    }


@pytest.mark.asyncio
async def test_native_chat_client_supports_all_structured_output_methods() -> None:
    fn_call = SimpleNamespace(
        id="call_struct",
        function=SimpleNamespace(
            name="_SampleOutput",
            arguments='{"summary": "fn", "score": 9}',
        ),
    )
    fake_sdk = _FakeAsyncOpenAI(
        [
            _fake_completion(content='{"summary": "schema", "score": 7}'),
            _fake_completion(content='```json\n{"summary": "mode", "score": 8}\n```'),
            _fake_completion(content="", tool_calls=[fn_call]),
            _fake_completion(content="not-json"),
        ]
    )
    client = OpenAIChatClient(
        model="gpt-5-mini",
        client=fake_sdk,  # type: ignore[arg-type]
    )

    out_schema = await client.with_structured_output(
        _SampleOutput, method="json_schema", strict=True
    ).ainvoke([("system", "s"), ("human", "h")])
    assert out_schema == _SampleOutput(summary="schema", score=7)
    assert fake_sdk.chat_calls[0]["response_format"]["type"] == "json_schema"
    assert fake_sdk.chat_calls[0]["response_format"]["json_schema"]["strict"] is True

    out_mode = await client.with_structured_output(
        _SampleOutput.model_json_schema(), method="json_mode", include_raw=True
    ).ainvoke([("system", "s"), ("human", "h")])
    assert out_mode["parsed"] == {"summary": "mode", "score": 8}
    assert out_mode["parsing_error"] is None
    assert isinstance(out_mode["raw"], AIMessage)
    assert fake_sdk.chat_calls[1]["response_format"] == {"type": "json_object"}

    out_fn = await client.with_structured_output(
        _SampleOutput, method="function_calling", strict=True
    ).ainvoke([("system", "s"), ("human", "h")])
    assert out_fn == _SampleOutput(summary="fn", score=9)
    assert fake_sdk.chat_calls[2]["tool_choice"] == {
        "type": "function",
        "function": {"name": "_SampleOutput"},
    }

    failed = await client.with_structured_output(
        _SampleOutput, method="json_mode", include_raw=True
    ).ainvoke([("system", "s"), ("human", "h")])
    assert failed["parsed"] is None
    assert failed["parsing_error"] is not None
    assert client.get_num_tokens("hello world") >= 2


@pytest.mark.asyncio
async def test_native_embedding_client_sends_raw_text_and_orders_vectors() -> None:
    fake_sdk = _FakeAsyncOpenAI(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(index=1, embedding=[0.3, 0.4]),
                    SimpleNamespace(index=0, embedding=[0.1, 0.2]),
                ]
            ),
            SimpleNamespace(
                data=[SimpleNamespace(index=0, embedding=[0.9, 0.8])]
            ),
        ]
    )
    client = OpenAIEmbeddingClient(
        model="nvidia/nemotron-3-embed-1b",
        dimensions=2,
        client=fake_sdk,  # type: ignore[arg-type]
    )

    assert await client.aembed_documents([]) == []
    docs = await client.aembed_documents(
        ["alpha", "beta"],
        extra_body={"input_type": "passage", "truncate": "END"},
    )
    query = await client.aembed_query(
        "gamma",
        extra_body={"input_type": "query", "truncate": "END"},
    )

    assert docs == [[0.1, 0.2], [0.3, 0.4]]
    assert query == [0.9, 0.8]
    assert fake_sdk.embedding_calls[0] == {
        "model": "nvidia/nemotron-3-embed-1b",
        "input": ["alpha", "beta"],
        "dimensions": 2,
        "extra_body": {"input_type": "passage", "truncate": "END"},
    }
    assert fake_sdk.embedding_calls[1]["input"] == ["gamma"]


@pytest.mark.asyncio
async def test_native_embedding_client_batches_large_document_lists() -> None:
    fake_sdk = _FakeAsyncOpenAI(
        [
            SimpleNamespace(
                data=[
                    SimpleNamespace(index=1, embedding=[2.0]),
                    SimpleNamespace(index=0, embedding=[1.0]),
                ]
            ),
            SimpleNamespace(
                data=[SimpleNamespace(index=0, embedding=[3.0])]
            ),
        ]
    )
    client = OpenAIEmbeddingClient(
        model="nvidia/nemotron-3-embed-1b",
        dimensions=1,
        batch_size=2,
        client=fake_sdk,  # type: ignore[arg-type]
    )

    vectors = await client.aembed_documents(
        ["doc-1", "doc-2", "doc-3"],
        extra_body={"input_type": "passage"},
    )

    assert vectors == [[1.0], [2.0], [3.0]]
    assert [call["input"] for call in fake_sdk.embedding_calls] == [
        ["doc-1", "doc-2"],
        ["doc-3"],
    ]


@pytest.mark.asyncio
async def test_native_chat_client_translates_openai_reasoning_model_params() -> None:
    fake_sdk = _FakeAsyncOpenAI(
        [
            _fake_completion(content='{"summary": "ok", "score": 5}'),
            _fake_completion(content='{"summary": "ds", "score": 6}'),
        ]
    )
    openai_client = OpenAIChatClient(
        model="gpt-5-mini",
        temperature=0,
        max_tokens=400,
        client=fake_sdk,  # type: ignore[arg-type]
    )
    await openai_client.with_structured_output(_SampleOutput).ainvoke(
        [HumanMessage("hi")]
    )
    assert "temperature" not in fake_sdk.chat_calls[0]
    assert "max_tokens" not in fake_sdk.chat_calls[0]
    assert fake_sdk.chat_calls[0]["max_completion_tokens"] == 400

    deepseek_client = OpenAIChatClient(
        model="deepseek-v4-flash",
        base_url="https://api.deepseek.com",
        temperature=0,
        max_tokens=400,
        client=fake_sdk,  # type: ignore[arg-type]
    )
    await deepseek_client.with_structured_output(_SampleOutput).ainvoke(
        [HumanMessage("hi")]
    )
    assert fake_sdk.chat_calls[1]["temperature"] == 0
    assert fake_sdk.chat_calls[1]["max_tokens"] == 400
    assert "max_completion_tokens" not in fake_sdk.chat_calls[1]


@pytest.mark.asyncio
async def test_native_chat_client_handles_special_tokens_and_refusals() -> None:
    from app.chat.rag.indexing import TiktokenCodec

    class _DefaultFieldOutput(BaseModel):
        default: str
        note: str = "fallback"

    special_marker = "<" + "|endoftext|" + ">"
    fake_sdk = _FakeAsyncOpenAI(
        [
            SimpleNamespace(id="empty", choices=[], usage=None),
            SimpleNamespace(
                id="refused",
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(
                            content="",
                            tool_calls=None,
                            reasoning_content=None,
                            refusal="policy refusal",
                        ),
                    )
                ],
                usage=None,
            ),
            _fake_completion(content='{"default": "kept", "note": "ok"}'),
        ]
    )
    client = OpenAIChatClient(
        model="gpt-5-mini",
        client=fake_sdk,  # type: ignore[arg-type]
    )

    assert client.get_num_tokens(f"prefix {special_marker} suffix") > 0
    assert len(TiktokenCodec("gpt-5-mini").encode(f"prefix {special_marker}")) > 0

    with pytest.raises(ValueError, match="Unsupported structured output method"):
        client.with_structured_output(_SampleOutput, method="unknown")

    with pytest.raises(ValueError, match="no choices"):
        await client.with_structured_output(_SampleOutput).ainvoke([HumanMessage("hi")])

    refused = await client.with_structured_output(
        _SampleOutput, include_raw=True
    ).ainvoke([HumanMessage("hi")])
    assert refused["raw"].response_metadata["refusal"] == "policy refusal"
    assert isinstance(refused["parsing_error"], ValueError)
    assert "policy refusal" in str(refused["parsing_error"])

    parsed = await client.with_structured_output(
        _DefaultFieldOutput, strict=True
    ).ainvoke([AIMessage(content=""), HumanMessage("hi")])
    assert parsed == _DefaultFieldOutput(default="kept", note="ok")
    sent_messages = fake_sdk.chat_calls[2]["messages"]
    assert sent_messages[0] == {"role": "assistant", "content": ""}
    schema_props = fake_sdk.chat_calls[2]["response_format"]["json_schema"][
        "schema"
    ]["properties"]
    assert "default" in schema_props
    assert "default" not in schema_props["note"]


@pytest.mark.asyncio
async def test_native_clients_close_only_owned_sdk_instances(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[str] = []

    class _ClosableSDK:
        def __init__(self, label: str = "owned", **kwargs: Any) -> None:
            del kwargs
            self.label = label

        async def close(self) -> None:
            closed.append(self.label)

    monkeypatch.setattr(ai_clients, "AsyncOpenAI", _ClosableSDK)

    owned_chat = OpenAIChatClient(model="gpt-5-mini", api_key="k")
    owned_chat._ensure_client()
    await owned_chat.aclose()

    injected = _ClosableSDK("injected")
    borrowed_chat = OpenAIChatClient(
        model="gpt-5-mini",
        client=injected,  # type: ignore[arg-type]
    )
    await borrowed_chat.aclose()

    owned_embed = OpenAIEmbeddingClient(model="text-embedding-3-small", api_key="k")
    owned_embed._ensure_client()
    await owned_embed.aclose()

    assert closed == ["owned", "owned"]
