from typing import Any

from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from openai import AsyncOpenAI

from app.core.config import ThinkingEffort, ThinkingMode, settings


def create_chat_model(**kwargs: Any) -> ChatOpenAI:
    return ChatOpenAI(
        api_key=settings.LLM_API_KEY_VALUE,
        base_url=settings.LLM_BASE_URL_VALUE,
        organization=settings.LLM_ORGANIZATION,
        **kwargs,
    )


def create_fast_chat_model(**kwargs: Any) -> ChatOpenAI:
    model = kwargs.get("model")
    if (
        isinstance(model, str)
        and model.startswith("deepseek-v4-")
        and settings.LLM_BASE_URL_VALUE.rstrip("/")
        == "https://api.deepseek.com"
    ):
        if (
            settings.LLM_THINKING == ThinkingMode.DISABLED
            or settings.LLM_THINKING_EFFORT == ThinkingEffort.NONE
        ):
            kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
        else:
            kwargs["extra_body"] = {
                "reasoning": {"effort": settings.LLM_THINKING_EFFORT.value}
            }
    return create_chat_model(**kwargs)


def create_embedding_model(**kwargs: Any) -> OpenAIEmbeddings:
    model = kwargs.get("model")
    if isinstance(model, str) and model.startswith("nvidia/"):
        kwargs.setdefault("check_embedding_ctx_length", False)
    return OpenAIEmbeddings(
        api_key=settings.CHAT_EMBEDDING_API_KEY_VALUE,
        base_url=settings.CHAT_EMBEDDING_BASE_URL_VALUE,
        organization=settings.CHAT_EMBEDDING_ORGANIZATION_VALUE,
        **kwargs,
    )


def create_responses_client() -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL,
        organization=settings.OPENAI_ORGANIZATION,
    )
