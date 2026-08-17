from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from time import perf_counter_ns
from typing import Any

from app.chat.schemas import AnswerEvidencePack, ApprovedEvidenceRecord
from app.chat.skills.contracts import SkillExecution, SkillProvider
from app.chat.skills.registry import SkillRegistry, get_skill_registry

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")


class DeterministicSkillExecutor:
    """Evaluate declared skill inputs against approved provider evidence."""

    def __init__(self, registry: SkillRegistry | None = None) -> None:
        self._registry = registry or get_skill_registry()

    def evaluate(
        self,
        skill_ids: Iterable[str],
        evidence: AnswerEvidencePack,
    ) -> tuple[SkillExecution, ...]:
        return tuple(
            self._evaluate_one(skill_id, evidence)
            for skill_id in dict.fromkeys(skill_ids)
        )

    def _evaluate_one(
        self,
        skill_id: str,
        evidence: AnswerEvidencePack,
    ) -> SkillExecution:
        started = perf_counter_ns()
        definition = self._registry.get(skill_id)
        records = [
            record
            for record in evidence.records
            if _record_supports_skill(record, skill_id)
        ]
        providers = {
            provider
            for provider in definition.required_providers
            if any(_record_has_provider(record, provider) for record in records)
        }
        parsed_records = [(record, _record_payload(record)) for record in records]
        fields = {
            field
            for field in definition.required_evidence_fields
            if _field_is_available(skill_id, field, parsed_records)
        }
        missing_providers = [
            f"provider:{provider}"
            for provider in definition.required_providers
            if provider not in providers
        ]
        missing_fields = [
            field
            for field in definition.required_evidence_fields
            if field not in fields
        ]
        missing = tuple([*missing_providers, *missing_fields])
        available = tuple(
            [
                *(f"provider:{provider}" for provider in sorted(providers)),
                *sorted(fields),
            ]
        )
        if not available:
            status = "unavailable"
        elif missing:
            status = "partial"
        else:
            status = "completed"
        return SkillExecution(
            skill_id=skill_id,
            available_inputs=available,
            missing_inputs=missing,
            evidence_ids=tuple(record.candidate.evidence_id for record in records),
            duration_ms=(perf_counter_ns() - started) / 1_000_000,
            status=status,
        )


def _record_supports_skill(record: ApprovedEvidenceRecord, skill_id: str) -> bool:
    attributes = record.candidate.attributes
    selected = attributes.get("analysis_skill")
    return selected in {None, skill_id}


def _record_has_provider(
    record: ApprovedEvidenceRecord,
    provider: SkillProvider,
) -> bool:
    kind = record.candidate.source_kind
    if provider == "yahoo":
        return kind == "financial" and record.candidate.attributes.get("provider") in {
            "yfinance",
            "Yahoo Finance via yfinance",
        }
    if provider == "filing":
        return kind == "filing"
    if provider == "web":
        return kind == "web"
    return kind in {"intelligence", "graph"}


FieldProbe = Callable[[dict[str, Any], dict[str, Any]], bool]


def _field_is_available(
    skill_id: str,
    field: str,
    records: list[
        tuple[
            ApprovedEvidenceRecord,
            tuple[dict[str, Any], dict[str, Any]] | None,
        ]
    ],
) -> bool:
    probe = _FIELD_PROBES.get((skill_id, field))
    if probe is not None:
        return any(
            probe(root, data)
            for _record, payload in records
            if payload is not None
            for root, data in (payload,)
        )
    normalized = _normalize(field)
    for record, payload in records:
        if _has_substantive_key(record.candidate.attributes, normalized):
            return True
        if payload is not None and (
            _has_substantive_key(payload[0], normalized)
            or _has_substantive_key(payload[1], normalized)
        ):
            return True
        if normalized in _tokens(record.source_text):
            return True
    return False


def _record_payload(
    record: ApprovedEvidenceRecord,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    try:
        root = json.loads(record.source_text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(root, dict):
        return None
    data = root.get("data", root)
    return (root, data) if isinstance(data, dict) else None


def _data_paths(*paths: tuple[str, ...]) -> FieldProbe:
    return lambda _root, data: any(
        _is_substantive(_path_value(data, path)) for path in paths
    )


def _root_paths(*paths: tuple[str, ...]) -> FieldProbe:
    return lambda root, _data: any(
        _is_substantive(_path_value(root, path)) for path in paths
    )


def _both_data_paths(left: tuple[str, ...], right: tuple[str, ...]) -> FieldProbe:
    return lambda _root, data: all(
        _is_substantive(_path_value(data, path)) for path in (left, right)
    )


def _positive_data_path(path: tuple[str, ...]) -> FieldProbe:
    return lambda _root, data: (
        isinstance(value := _path_value(data, path), (int, float))
        and not isinstance(value, bool)
        and value > 0
    )


def _correlation_observations(_root: dict[str, Any], data: dict[str, Any]) -> bool:
    pairs = data.get("pairs")
    return isinstance(pairs, list) and any(
        isinstance(pair, dict)
        and isinstance(pair.get("observations"), (int, float))
        and not isinstance(pair.get("observations"), bool)
        and pair["observations"] > 1
        for pair in pairs
    )


def _correlation_tickers(_root: dict[str, Any], data: dict[str, Any]) -> bool:
    pairs = data.get("pairs")
    return isinstance(pairs, list) and any(
        isinstance(pair, dict) and _is_substantive(pair.get("comparison_symbol"))
        for pair in pairs
    )


def _never_available(_root: dict[str, Any], _data: dict[str, Any]) -> bool:
    return False


_FIELD_PROBES: dict[tuple[str, str], FieldProbe] = {
    ("company-valuation", "current_price"): _data_paths(("quote", "currentPrice")),
    ("company-valuation", "financial_statements"): _data_paths(
        ("annual_income",),
        ("annual_cash_flow",),
        ("annual_balance_sheet",),
    ),
    ("company-valuation", "shares_outstanding"): _data_paths(
        ("quote", "sharesOutstanding")
    ),
    ("earnings-preview", "earnings_date"): _data_paths(("calendar",)),
    ("earnings-preview", "estimates"): _data_paths(
        ("earnings_estimates",), ("revenue_estimates",)
    ),
    ("earnings-preview", "earnings_history"): _data_paths(("earnings_history",)),
    ("earnings-recap", "actuals"): _data_paths(
        ("earnings_dates",),
        ("quarterly_income",),
        ("quarterly_cash_flow",),
    ),
    ("earnings-recap", "estimates"): _data_paths(("earnings_dates",)),
    ("earnings-recap", "price_history"): _data_paths(("recent_price_history",)),
    ("estimate-analysis", "earnings_estimates"): _data_paths(("earnings_estimates",)),
    ("estimate-analysis", "revenue_estimates"): _data_paths(("revenue_estimates",)),
    ("estimate-analysis", "revisions"): _data_paths(("eps_revisions",)),
    ("etf-premium", "market_price"): _data_paths(("quote", "currentPrice")),
    ("etf-premium", "NAV"): _data_paths(("quote", "navPrice")),
    ("etf-premium", "bid_ask"): _both_data_paths(("quote", "bid"), ("quote", "ask")),
    ("options-payoff", "option_legs"): _never_available,
    ("options-payoff", "spot_price"): _data_paths(("quote", "currentPrice")),
    ("sepa-strategy", "price_history"): _positive_data_path(
        ("observation_counts", "price_history")
    ),
    ("sepa-strategy", "volume_history"): _positive_data_path(
        ("observation_counts", "volume_history")
    ),
    ("stock-correlation", "adjusted_returns"): _correlation_observations,
    ("stock-correlation", "comparison_tickers"): _correlation_tickers,
    ("stock-liquidity", "bid_ask"): _both_data_paths(
        ("quote", "bid"), ("quote", "ask")
    ),
    ("stock-liquidity", "price_history"): _positive_data_path(
        ("observation_counts", "price_history")
    ),
    ("stock-liquidity", "volume_history"): _positive_data_path(
        ("observation_counts", "volume_history")
    ),
    ("yfinance-data", "retrieval_time"): _root_paths(("retrieved_at",)),
    ("yfinance-data", "currency"): _data_paths(("quote", "currency")),
}


def _path_value(value: dict[str, Any], path: tuple[str, ...]) -> object:
    current: object = value
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _has_substantive_key(value: object, normalized: str) -> bool:
    if isinstance(value, dict):
        return any(
            (_normalize(str(key)) == normalized and _is_substantive(child))
            or _has_substantive_key(child, normalized)
            for key, child in value.items()
        )
    if isinstance(value, list):
        return any(_has_substantive_key(child, normalized) for child in value)
    return False


def _is_substantive(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return True


def _tokens(value: str) -> set[str]:
    return {_normalize(token) for token in value.split() if token}


def _normalize(value: str) -> str:
    return _NON_ALPHANUMERIC.sub("", value.casefold())
