from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.chat.market.market_analysis_skills import MarketAnalysisSkill

InteractionMode = Literal["conversation", "clarification", "research"]
RetrievalStrategy = Literal["targeted_search", "section_read", "hybrid"]
RouteText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4_000)
]


class AgentRouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    interaction_mode: InteractionMode
    is_follow_up: bool
    analysis_skills: list[MarketAnalysisSkill] = Field(
        default_factory=list, max_length=3
    )
    retrieval_strategy: RetrievalStrategy = "targeted_search"
    resolved_question: RouteText | None = None
    response: RouteText | None = None

    @model_validator(mode="after")
    def validate_route_payload(self) -> "AgentRouteDecision":
        if len(self.analysis_skills) != len(set(self.analysis_skills)):
            raise ValueError("analysis skills must be unique")
        if self.interaction_mode == "research":
            if self.resolved_question is None or self.response is not None:
                raise ValueError("research route requires only resolved_question")
            return self
        if (
            self.response is None
            or self.resolved_question is not None
            or self.analysis_skills
        ):
            raise ValueError("non-research route requires only response")
        return self
