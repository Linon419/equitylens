import pytest
from openai import AsyncOpenAI
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel

from app.api.deps.chat import _pydantic_chat_model, _pydantic_thinking_body
from app.core.config import ThinkingEffort, ThinkingMode, settings


def _dummy_client() -> AsyncOpenAI:
    return AsyncOpenAI(api_key="test-key", max_retries=0)


def test_pydantic_chat_model_uses_responses_with_store_disabled_for_openai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "LLM_API_KEY", None)
    monkeypatch.setattr(settings, "LLM_BASE_URL", None)
    monkeypatch.setattr(settings, "CHAT_MODEL_OVERRIDE", "gpt-5-mini")

    model = _pydantic_chat_model(_dummy_client(), max_tokens=1_000, timeout=15)

    assert isinstance(model, OpenAIResponsesModel)
    assert model.settings is not None
    assert model.settings.get("openai_store") is False
    assert model.settings.get("max_tokens") == 1_000
    assert model.settings.get("timeout") == 15


def test_pydantic_chat_model_enables_deepseek_thinking_disabled_on_official_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "LLM_API_KEY", "deepseek-key")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com/")
    monkeypatch.setattr(settings, "CHAT_MODEL_OVERRIDE", "deepseek-v4-pro")
    monkeypatch.setattr(settings, "LLM_THINKING", ThinkingMode.DISABLED)

    model = _pydantic_chat_model(_dummy_client(), max_tokens=4_000, timeout=55)

    assert isinstance(model, OpenAIChatModel)
    assert model.settings is not None
    assert model.settings.get("extra_body") == {"thinking": {"type": "disabled"}}


def test_pydantic_chat_model_enables_deepseek_reasoning_effort_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "LLM_API_KEY", "deepseek-key")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "CHAT_MODEL_OVERRIDE", "deepseek-v4-chat")
    monkeypatch.setattr(settings, "LLM_THINKING", ThinkingMode.ENABLED)
    monkeypatch.setattr(settings, "LLM_THINKING_EFFORT", ThinkingEffort.HIGH)

    model = _pydantic_chat_model(_dummy_client(), max_tokens=4_000, timeout=55)

    assert isinstance(model, OpenAIChatModel)
    assert model.settings is not None
    assert model.settings.get("extra_body") == {"reasoning": {"effort": "high"}}


@pytest.mark.parametrize(
    ("model_override", "base_url"),
    [
        ("gpt-5-mini", "https://api.deepseek.com"),
        ("deepseek-v4-pro", "https://proxy.example.com/v1"),
        ("deepseek-v4-pro", None),
    ],
)
def test_pydantic_thinking_body_omitted_for_non_matching_model_or_host(
    monkeypatch: pytest.MonkeyPatch,
    model_override: str,
    base_url: str | None,
) -> None:
    monkeypatch.setattr(settings, "LLM_API_KEY", "custom-key")
    monkeypatch.setattr(settings, "LLM_BASE_URL", base_url)
    monkeypatch.setattr(settings, "CHAT_MODEL_OVERRIDE", model_override)
    monkeypatch.setattr(settings, "LLM_THINKING", ThinkingMode.DISABLED)

    assert _pydantic_thinking_body() is None
    model = _pydantic_chat_model(_dummy_client(), max_tokens=1_000, timeout=15)
    assert isinstance(model, OpenAIChatModel)
    assert model.settings is not None
    assert model.settings.get("extra_body") is None
