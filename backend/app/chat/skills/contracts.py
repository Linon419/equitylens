from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SkillProvider = Literal["filing", "structured_context", "web", "yahoo"]
SkillStatus = Literal["completed", "partial", "unavailable"]
RetrievalStrategy = Literal["targeted_search", "section_read", "hybrid"]


class SkillDefinition(BaseModel):
    """Validated routing metadata plus the upstream instruction source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str = Field(min_length=1, max_length=8_000)
    source_path: Path
    trigger_hints: tuple[str, ...] = Field(min_length=1)
    required_providers: tuple[SkillProvider, ...] = Field(min_length=1)
    required_evidence_fields: tuple[str, ...] = ()
    output_contract: tuple[str, ...] = Field(min_length=1)
    context_limit_bytes: int = Field(default=16_384, ge=1_024, le=65_536)

    @field_validator(
        "trigger_hints",
        "required_providers",
        "required_evidence_fields",
        "output_contract",
    )
    @classmethod
    def unique_non_empty_values(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(value.strip() for value in values)
        if any(not value for value in cleaned):
            raise ValueError("skill metadata values must be non-empty")
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("skill metadata values must be unique")
        return cleaned


class SkillSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    interaction_mode: Literal["conversation", "clarification", "research"] = (
        "research"
    )
    is_follow_up: bool = False
    selected_ids: list[str] = Field(default_factory=list, max_length=3)
    confidence: float = Field(ge=0, le=1)
    resolved_question: str | None = Field(default=None, max_length=4_000)
    response: str | None = Field(default=None, max_length=4_000)
    retrieval_strategy: RetrievalStrategy = "targeted_search"

    @field_validator("selected_ids")
    @classmethod
    def unique_skill_ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("selected skill IDs must be unique")
        return values

    @model_validator(mode="after")
    def interaction_payload_is_consistent(self) -> "SkillSelection":
        if self.interaction_mode == "research":
            if not self.resolved_question or self.response is not None:
                raise ValueError("research selection requires resolved_question")
            return self
        if self.response is None or self.resolved_question is not None:
            raise ValueError("plain selection requires response")
        if self.selected_ids:
            raise ValueError("plain selection cannot select skills")
        return self


class SkillExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    skill_id: str
    available_inputs: tuple[str, ...] = ()
    missing_inputs: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    duration_ms: float = Field(ge=0)
    status: SkillStatus

    @model_validator(mode="after")
    def status_matches_inputs(self) -> "SkillExecution":
        if self.status == "completed" and self.missing_inputs:
            raise ValueError("completed skill execution cannot have missing inputs")
        if self.status == "unavailable" and self.available_inputs:
            raise ValueError("unavailable skill execution cannot have available inputs")
        return self
