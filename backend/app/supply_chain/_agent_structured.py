import json
from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ValidationError

from app.supply_chain.schemas import (
    GraphDraft,
    GraphVerification,
    SourcePlan,
)

TRUNCATION_MARKER = "\n[TRUNCATED]"


def parse_structured_result[ResultT: BaseModel](
    schema: type[ResultT],
    raw_result: Any,
) -> tuple[ResultT, dict[str, object]]:
    metadata: dict[str, object] = {}
    result = raw_result
    if isinstance(raw_result, dict) and "parsed" in raw_result:
        if raw_result.get("parsing_error") is not None:
            raise ValueError("structured parsing failed")
        result = raw_result.get("parsed")
        raw_message = raw_result.get("raw")
        metadata = message_metadata(raw_message)
    result = normalize_provider_result(schema, result)
    return schema.model_validate(result), metadata


def message_metadata(message: Any) -> dict[str, object]:
    response_metadata = getattr(message, "response_metadata", {}) or {}
    usage_metadata = getattr(message, "usage_metadata", {}) or {}
    return {
        "request_id": response_metadata.get("id"),
        "input_tokens": usage_metadata.get("input_tokens"),
        "output_tokens": usage_metadata.get("output_tokens"),
        "finish_reason": response_metadata.get("finish_reason"),
    }


def normalize_provider_result(
    schema: type[BaseModel],
    result: Any,
) -> Any:
    if schema is not GraphDraft or not isinstance(result, dict):
        return result
    normalized = deepcopy(result)
    for node in normalized.get("nodes", []):
        if not isinstance(node, dict):
            continue
        label = node.get("label_en")
        seen = {label.casefold()} if isinstance(label, str) else set()
        aliases: list[str] = []
        for alias in node.get("aliases", []):
            if not isinstance(alias, str) or alias.casefold() in seen:
                continue
            seen.add(alias.casefold())
            aliases.append(alias)
        node["aliases"] = aliases
        node["resolution_status"] = None
        node["resolution_basis"] = None
    for edge in normalized.get("edges", []):
        if not isinstance(edge, dict):
            continue
        references: list[dict[str, Any]] = []
        seen_references: set[tuple[object, ...]] = set()
        for reference in edge.get("evidence_refs", []):
            if not isinstance(reference, dict):
                continue
            identity = tuple(
                reference.get(field)
                for field in (
                    "source_key",
                    "excerpt",
                    "locator",
                    "support_role",
                )
            )
            if identity in seen_references:
                continue
            seen_references.add(identity)
            references.append(reference)
        edge["evidence_refs"] = references
    return normalized


def validation_issue_summary(error: ValidationError | ValueError) -> str:
    if not isinstance(error, ValidationError):
        return "semantic_or_parse_error"
    issues = [
        str(issue.get("type", "validation_error"))
        for issue in error.errors(include_input=False)[:8]
    ]
    return ",".join(issues) or "validation_error"


def structured_repair_instruction(
    error: ValidationError | ValueError | None = None,
) -> str:
    lines = [
        "The previous structured output failed validation.",
        "Return the complete JSON value again and satisfy every schema constraint.",
    ]
    if isinstance(error, ValueError):
        lines.append(f"Validation issue: {str(error)[:240]}")
    if not isinstance(error, ValidationError):
        return " ".join(lines)
    lines.append("Correct these validation issues:")
    for issue in error.errors(include_input=False)[:8]:
        location = ".".join(str(part) for part in issue.get("loc", ())) or "$"
        issue_type = str(issue.get("type", "validation_error"))
        message = str(issue.get("msg", "invalid value"))
        lines.append(f"- {location}: {issue_type} ({message})")
    return "\n".join(lines)


def safe_error_code(value: Any) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        return None
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
    if any(character not in allowed for character in value):
        return None
    return value


def strict_output_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    require_all_schema_properties(schema)
    return schema


def require_all_schema_properties(value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            require_all_schema_properties(item)
        return
    if not isinstance(value, dict):
        return
    value.pop("default", None)
    properties = value.get("properties")
    if isinstance(properties, dict):
        value["additionalProperties"] = False
        value["required"] = list(properties)
    for item in value.values():
        require_all_schema_properties(item)


def validate_source_plan(plan: SourcePlan, fetched_ids: set[str]) -> None:
    if not set(plan.selected_source_ids) <= fetched_ids:
        raise ValueError("source plan selected an unfetched source")


def ensure_source_plan_coverage(
    plan: SourcePlan,
    fetched_source_order: Sequence[str],
) -> SourcePlan:
    selected = list(plan.selected_source_ids)
    for source_id in fetched_source_order:
        if source_id in selected:
            continue
        if len(selected) >= 6:
            break
        selected.append(source_id)
    if selected == plan.selected_source_ids:
        return plan
    return plan.model_copy(update={"selected_source_ids": selected})


def validate_draft(draft: GraphDraft, source_keys: set[str]) -> None:
    if len(draft.nodes) < 12:
        raise ValueError("draft must include at least 12 nodes")
    if len(draft.edges) < 11:
        raise ValueError("draft must include at least 11 edges")
    if any(
        node.resolution_status is not None or node.resolution_basis is not None
        for node in draft.nodes
    ):
        raise ValueError("model output included server-owned resolution audit")
    cited = {
        reference.source_key for edge in draft.edges for reference in edge.evidence_refs
    }
    if not cited <= source_keys:
        raise ValueError("draft cited an unknown source")


def sanitize_draft_source_refs(
    draft: GraphDraft,
    source_keys: set[str],
) -> GraphDraft:
    payload = draft.model_dump(mode="json")
    for edge in payload["edges"]:
        edge["evidence_refs"] = [
            reference
            for reference in edge["evidence_refs"]
            if reference["source_key"] in source_keys
        ]
        if edge["evidence_status"] in {"verified", "potential"} and not edge[
            "evidence_refs"
        ]:
            edge["evidence_status"] = "internal"
    return GraphDraft.model_validate(payload)


def validate_verification(
    verification: GraphVerification,
    *,
    edge_keys: set[str],
    source_keys: set[str],
) -> None:
    returned_edges = {decision.edge_key for decision in verification.edge_verifications}
    if returned_edges != edge_keys:
        raise ValueError("verification edge membership is incomplete")
    cited = {
        reference.source_key
        for decision in verification.edge_verifications
        for reference in decision.evidence_refs
    }
    if not cited <= source_keys:
        raise ValueError("verification cited an unknown source")


def truncate_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    if limit <= len(TRUNCATION_MARKER):
        return TRUNCATION_MARKER[:limit]
    return f"{value[: limit - len(TRUNCATION_MARKER)]}{TRUNCATION_MARKER}"


def truncate_to_tokens(
    value: str,
    limit: int,
    count_tokens: Callable[[str], int],
) -> str:
    if count_tokens(value) <= limit:
        return value
    if count_tokens(TRUNCATION_MARKER) > limit:
        return ""
    low = 0
    high = len(value)
    candidate = TRUNCATION_MARKER
    while low <= high:
        midpoint = (low + high) // 2
        proposed = f"{value[:midpoint]}{TRUNCATION_MARKER}"
        if count_tokens(proposed) <= limit:
            candidate = proposed
            low = midpoint + 1
        else:
            high = midpoint - 1
    while candidate and count_tokens(candidate) > limit:
        candidate = candidate[:-1]
    return candidate


def utf8_token_bound(value: str) -> int:
    return len(value.encode("utf-8"))


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
