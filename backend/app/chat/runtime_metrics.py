from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(slots=True)
class RuntimeMetrics:
    stage_duration_ms: dict[str, float] = field(default_factory=dict)
    provider_calls: int = 0
    prompt_bytes: int = 0
    model_calls: int = 0
    validation_retries: int = 0


_CURRENT_METRICS: ContextVar[RuntimeMetrics | None] = ContextVar(
    "chat_runtime_metrics",
    default=None,
)


def begin_runtime_metrics(metrics: RuntimeMetrics) -> None:
    _CURRENT_METRICS.set(metrics)


def end_runtime_metrics() -> None:
    _CURRENT_METRICS.set(None)


def record_model_usage(requests: int) -> None:
    metrics = _CURRENT_METRICS.get()
    if metrics is None:
        return
    metrics.model_calls += requests
    metrics.validation_retries += max(0, requests - 1)


def record_prompt_bytes(size: int) -> None:
    metrics = _CURRENT_METRICS.get()
    if metrics is not None:
        metrics.prompt_bytes += size


def record_provider_call() -> None:
    metrics = _CURRENT_METRICS.get()
    if metrics is not None:
        metrics.provider_calls += 1
