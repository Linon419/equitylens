from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import tiktoken
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.core.config import ThinkingEffort, ThinkingMode, settings


@dataclass
class BaseMessage:
    content: str = ""


@dataclass
class SystemMessage(BaseMessage):
    pass


@dataclass
class HumanMessage(BaseMessage):
    pass


@dataclass
class AIMessage(BaseMessage):
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    response_metadata: dict[str, Any] = field(default_factory=dict)
    usage_metadata: dict[str, Any] = field(default_factory=dict)
    reasoning_content: str | None = None


@dataclass
class ToolMessage(BaseMessage):
    tool_call_id: str = ""


MessageInput = BaseMessage | tuple[str, str] | dict[str, Any]


def _serialize_message(message: MessageInput) -> dict[str, Any]:
    if isinstance(message, dict):
        return dict(message)
    if isinstance(message, tuple):
        role, content = message
        mapped_role = {
            "system": "system",
            "human": "user",
            "user": "user",
            "ai": "assistant",
            "assistant": "assistant",
            "tool": "tool",
        }.get(role, role)
        return {"role": mapped_role, "content": content}
    if isinstance(message, SystemMessage):
        return {"role": "system", "content": message.content}
    if isinstance(message, HumanMessage):
        return {"role": "user", "content": message.content}
    if isinstance(message, ToolMessage):
        return {
            "role": "tool",
            "content": message.content,
            "tool_call_id": message.tool_call_id,
        }
    if isinstance(message, AIMessage):
        payload: dict[str, Any] = {
            "role": "assistant",
            "content": message.content or None,
        }
        if message.tool_calls:
            payload["tool_calls"] = [
                {
                    "id": str(call.get("id", "")),
                    "type": "function",
                    "function": {
                        "name": str(call.get("name", "")),
                        "arguments": (
                            call["args"]
                            if isinstance(call.get("args"), str)
                            else json.dumps(
                                call.get("args", {}), ensure_ascii=False
                            )
                        ),
                    },
                }
                for call in message.tool_calls
            ]
        if message.reasoning_content is not None:
            payload["reasoning_content"] = message.reasoning_content
        return payload
    raise TypeError(f"Unsupported chat message type: {type(message).__name__}")


def _strict_schema_node(node: Any) -> Any:
    if isinstance(node, list):
        return [_strict_schema_node(item) for item in node]
    if not isinstance(node, dict):
        return node
    cleaned = {
        key: _strict_schema_node(value)
        for key, value in node.items()
        if key != "default"
    }
    if cleaned.get("type") == "object" or "properties" in cleaned:
        properties = cleaned.get("properties")
        if isinstance(properties, dict):
            cleaned["required"] = list(properties.keys())
        cleaned["additionalProperties"] = False
    return cleaned


def _schema_name_and_payload(
    schema: type[BaseModel] | dict[str, Any],
    *,
    strict: bool,
) -> tuple[str, dict[str, Any]]:
    if isinstance(schema, dict):
        name = str(schema.get("title") or "structured_output")
        payload = _strict_schema_node(schema) if strict else dict(schema)
        return name, payload
    raw = schema.model_json_schema()
    name = str(raw.get("title") or schema.__name__)
    payload = _strict_schema_node(raw) if strict else raw
    return name, payload


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _extract_ai_message(completion: Any) -> AIMessage:
    choice = completion.choices[0]
    message = choice.message
    content = message.content if isinstance(message.content, str) else ""
    tool_calls: list[dict[str, Any]] = []
    for raw_call in getattr(message, "tool_calls", None) or []:
        function = getattr(raw_call, "function", None)
        raw_args = getattr(function, "arguments", "{}") if function else "{}"
        parsed_args: Any
        if isinstance(raw_args, str):
            try:
                parsed_args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError:
                parsed_args = raw_args
        else:
            parsed_args = raw_args
        tool_calls.append(
            {
                "id": str(getattr(raw_call, "id", "")),
                "name": str(getattr(function, "name", "") if function else ""),
                "args": parsed_args,
                "type": "tool_call",
            }
        )
    usage = getattr(completion, "usage", None)
    usage_metadata: dict[str, Any] = {}
    if usage is not None:
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
        if prompt_tokens is not None:
            usage_metadata["input_tokens"] = prompt_tokens
        if completion_tokens is not None:
            usage_metadata["output_tokens"] = completion_tokens
    response_metadata = {
        "id": getattr(completion, "id", None),
        "finish_reason": getattr(choice, "finish_reason", None),
    }
    reasoning_content = getattr(message, "reasoning_content", None)
    return AIMessage(
        content=content,
        tool_calls=tool_calls,
        response_metadata=response_metadata,
        usage_metadata=usage_metadata,
        reasoning_content=(
            reasoning_content if isinstance(reasoning_content, str) else None
        ),
    )


class _ToolBoundChatRunnable:
    def __init__(
        self,
        owner: OpenAIChatClient,
        tools: Sequence[type[BaseModel]],
        *,
        strict: bool,
        parallel_tool_calls: bool,
    ) -> None:
        self._owner = owner
        self._parallel_tool_calls = parallel_tool_calls
        self._tool_defs = [
            {
                "type": "function",
                "function": {
                    "name": tool.__name__,
                    "description": (tool.__doc__ or tool.__name__).strip(),
                    "parameters": _schema_name_and_payload(tool, strict=strict)[1],
                    "strict": strict,
                },
            }
            for tool in tools
        ]

    async def ainvoke(self, messages: Sequence[MessageInput]) -> AIMessage:
        completion = await self._owner._create_completion(
            messages,
            tools=self._tool_defs,
            parallel_tool_calls=self._parallel_tool_calls,
        )
        return _extract_ai_message(completion)


class _StructuredChatRunnable:
    def __init__(
        self,
        owner: OpenAIChatClient,
        schema: type[BaseModel] | dict[str, Any],
        *,
        method: str,
        strict: bool | None,
        include_raw: bool,
    ) -> None:
        self._owner = owner
        self._schema = schema
        self._method = method
        self._strict = strict
        self._include_raw = include_raw

    async def ainvoke(self, messages: Sequence[MessageInput]) -> Any:
        extra_kwargs: dict[str, Any] = {}
        if self._method == "json_mode":
            extra_kwargs["response_format"] = {"type": "json_object"}
        elif self._method == "function_calling":
            use_strict = True if self._strict is None else bool(self._strict)
            name, payload = _schema_name_and_payload(
                self._schema, strict=use_strict
            )
            fn_spec: dict[str, Any] = {
                "name": name,
                "description": f"Return structured {name} payload.",
                "parameters": payload,
            }
            if self._strict is not None:
                fn_spec["strict"] = bool(self._strict)
            extra_kwargs["tools"] = [{"type": "function", "function": fn_spec}]
            extra_kwargs["tool_choice"] = {
                "type": "function",
                "function": {"name": name},
            }
        else:
            use_strict = True if self._strict is None else bool(self._strict)
            name, payload = _schema_name_and_payload(
                self._schema, strict=use_strict
            )
            extra_kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": name,
                    "strict": use_strict,
                    "schema": payload,
                },
            }

        completion = await self._owner._create_completion(
            messages, **extra_kwargs
        )
        ai_message = _extract_ai_message(completion)
        parsed: Any = None
        parsing_error: Exception | None = None
        try:
            raw_payload = self._extract_payload(ai_message)
            if isinstance(self._schema, type) and issubclass(
                self._schema, BaseModel
            ):
                parsed = self._schema.model_validate(raw_payload)
            else:
                parsed = raw_payload
        except Exception as exc:
            parsing_error = exc
            if not self._include_raw:
                raise

        if self._include_raw:
            return {
                "raw": ai_message,
                "parsed": parsed,
                "parsing_error": parsing_error,
            }
        return parsed

    def _extract_payload(self, message: AIMessage) -> Any:
        if self._method == "function_calling":
            if not message.tool_calls:
                raise ValueError(
                    "Structured function_calling response contained no tool calls"
                )
            args = message.tool_calls[0].get("args")
            if isinstance(args, str):
                return json.loads(_strip_code_fence(args))
            return args
        cleaned = _strip_code_fence(message.content)
        if not cleaned:
            raise ValueError("Structured response content is empty")
        return json.loads(cleaned)


class OpenAIChatClient:
    """Thin native AsyncOpenAI chat client supporting tools and structured outputs."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        organization: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        max_tokens: int | None = None,
        max_retries: int | None = None,
        extra_body: dict[str, Any] | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.model = model
        self.model_name = model
        self.api_key = api_key
        self.base_url = base_url
        self.organization = organization
        self.temperature = temperature
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.extra_body = dict(extra_body) if extra_body is not None else None
        self._client = client

    def _ensure_client(self) -> AsyncOpenAI:
        if self._client is None:
            kwargs: dict[str, Any] = {
                "api_key": self.api_key,
                "base_url": self.base_url,
                "organization": self.organization,
            }
            if self.timeout is not None:
                kwargs["timeout"] = self.timeout
            if self.max_retries is not None:
                kwargs["max_retries"] = self.max_retries
            self._client = AsyncOpenAI(**kwargs)
        return self._client

    def get_num_tokens(self, value: str) -> int:
        try:
            encoding = tiktoken.encoding_for_model(self.model_name)
        except KeyError:
            encoding = tiktoken.get_encoding("cl100k_base")
        return len(encoding.encode(value))

    def bind_tools(
        self,
        tools: Sequence[type[BaseModel]],
        *,
        strict: bool = True,
        parallel_tool_calls: bool = False,
    ) -> _ToolBoundChatRunnable:
        return _ToolBoundChatRunnable(
            self,
            tools,
            strict=strict,
            parallel_tool_calls=parallel_tool_calls,
        )

    def with_structured_output(
        self,
        schema: type[BaseModel] | dict[str, Any],
        *,
        method: str = "json_schema",
        strict: bool | None = None,
        include_raw: bool = False,
    ) -> _StructuredChatRunnable:
        return _StructuredChatRunnable(
            self,
            schema,
            method=method,
            strict=strict,
            include_raw=include_raw,
        )

    async def _create_completion(
        self,
        messages: Sequence[MessageInput],
        **extra_kwargs: Any,
    ) -> Any:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [_serialize_message(item) for item in messages],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if self.extra_body is not None:
            payload["extra_body"] = dict(self.extra_body)
        payload.update(extra_kwargs)
        return await self._ensure_client().chat.completions.create(**payload)


class OpenAIEmbeddingClient:
    """Thin native AsyncOpenAI embeddings client sending raw text strings."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        organization: str | None = None,
        dimensions: int | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.organization = organization
        self.dimensions = dimensions
        self._client = client

    def _ensure_client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                organization=self.organization,
            )
        return self._client

    async def aembed_documents(
        self,
        texts: list[str],
        *,
        extra_body: dict[str, Any] | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        kwargs: dict[str, Any] = {
            "model": self.model,
            "input": texts,
        }
        if self.dimensions is not None:
            kwargs["dimensions"] = self.dimensions
        if extra_body is not None:
            kwargs["extra_body"] = extra_body
        response = await self._ensure_client().embeddings.create(**kwargs)
        ordered = sorted(response.data, key=lambda item: item.index)
        return [list(item.embedding) for item in ordered]

    async def aembed_query(
        self,
        text: str,
        *,
        extra_body: dict[str, Any] | None = None,
    ) -> list[float]:
        vectors = await self.aembed_documents([text], extra_body=extra_body)
        return vectors[0]


def create_chat_model(**kwargs: Any) -> OpenAIChatClient:
    return OpenAIChatClient(
        api_key=settings.LLM_API_KEY_VALUE,
        base_url=settings.LLM_BASE_URL_VALUE,
        organization=settings.LLM_ORGANIZATION,
        **kwargs,
    )


def create_fast_chat_model(**kwargs: Any) -> OpenAIChatClient:
    model = kwargs.get("model")
    base_url = (settings.LLM_BASE_URL_VALUE or "").rstrip("/")
    if (
        isinstance(model, str)
        and model.startswith("deepseek-v4-")
        and base_url == "https://api.deepseek.com"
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


def create_embedding_model(**kwargs: Any) -> OpenAIEmbeddingClient:
    return OpenAIEmbeddingClient(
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
