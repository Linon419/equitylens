from types import SimpleNamespace
from typing import Any

import pytest

from app.core import ai_clients
from app.core.config import ThinkingEffort, ThinkingMode


@pytest.fixture
def recording_clients(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    recorded: dict[str, dict[str, Any]] = {}

    def record(name: str):
        def constructor(**kwargs: Any) -> object:
            recorded[name] = kwargs
            return object()

        return constructor

    monkeypatch.setattr(ai_clients, "ChatOpenAI", record("chat"))
    monkeypatch.setattr(ai_clients, "OpenAIEmbeddings", record("embeddings"))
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


def test_nvidia_embeddings_send_text_instead_of_openai_token_ids(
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
        "check_embedding_ctx_length": False,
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
        "check_embedding_ctx_length": False,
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
