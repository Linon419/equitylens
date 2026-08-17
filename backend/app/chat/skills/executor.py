from __future__ import annotations

import json
import re
from collections.abc import Iterable
from time import perf_counter_ns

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
        searchable = _searchable_tokens(records)
        fields = {
            field
            for field in definition.required_evidence_fields
            if _normalize(field) in searchable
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
        return kind == "financial" and record.candidate.attributes.get(
            "provider"
        ) in {"yfinance", "Yahoo Finance via yfinance"}
    if provider == "filing":
        return kind == "filing"
    if provider == "web":
        return kind == "web"
    return kind in {"intelligence", "graph"}


def _searchable_tokens(records: list[ApprovedEvidenceRecord]) -> set[str]:
    tokens: set[str] = set()
    for record in records:
        tokens.update(_flatten_tokens(record.candidate.attributes))
        try:
            tokens.update(_flatten_tokens(json.loads(record.source_text)))
        except (TypeError, ValueError, json.JSONDecodeError):
            tokens.update(_tokens(record.source_text))
    return tokens


def _flatten_tokens(value: object) -> set[str]:
    if isinstance(value, dict):
        output: set[str] = set()
        for key, child in value.items():
            output.add(_normalize(str(key)))
            output.update(_flatten_tokens(child))
        return output
    if isinstance(value, list):
        output: set[str] = set()
        for child in value:
            output.update(_flatten_tokens(child))
        return output
    return _tokens(str(value))


def _tokens(value: str) -> set[str]:
    return {_normalize(token) for token in value.split() if token}


def _normalize(value: str) -> str:
    return _NON_ALPHANUMERIC.sub("", value.casefold())
