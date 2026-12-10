from pathlib import Path

import pytest
from pydantic_ai import ModelRetry, models
from pydantic_ai.exceptions import (
    ModelHTTPError,
    ToolRetryError,
    UnexpectedModelBehavior,
)
from pydantic_ai.models.test import TestModel

from app.chat.agent.pydantic_agents import (
    AnswerProviderError,
    PydanticAIAnswerAgent,
    PydanticAIIntentRouter,
)
from app.chat.runtime_metrics import (
    RuntimeMetrics,
    begin_runtime_metrics,
    end_runtime_metrics,
)
from app.chat.skills.contracts import SkillExecution
from app.chat.skills.registry import get_skill_registry

models.ALLOW_MODEL_REQUESTS = False
pytestmark = pytest.mark.asyncio
_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/chat"


def _evidence_pack():
    from app.chat.schemas import AnswerEvidencePack

    return AnswerEvidencePack.model_validate_json(
        (_FIXTURES / "aapl_evidence.json").read_text()
    )


def _answer_plan():
    from app.chat.schemas import ResearchAnswerPlan

    return ResearchAnswerPlan.model_validate(
        {
            "direct_conclusion": {"text": "Revenue grew.", "citation_ids": []},
            "key_evidence": [{"text": "Reported growth.", "citation_ids": []}],
            "risks_and_uncertainties": [{"text": "Macro risk.", "citation_ids": []}],
            "sources": [],
            "evidence_coverage": "complete",
            "web_search_used": False,
        }
    )


async def test_known_finance_intent_uses_zero_model_calls() -> None:
    model = TestModel(
        custom_output_args={
            "interaction_mode": "clarification",
            "confidence": 0.1,
            "response": "unused",
        }
    )
    router = PydanticAIIntentRouter(model)

    route = await router.route(
        question="预估一下下周的股价会是多少",
        company_name="Apple Inc.",
        symbol="AAPL",
        locale="zh-CN",
        history=[],
    )

    assert route.analysis_skills == ["yfinance-data", "sepa-strategy"]
    assert model.last_model_request_parameters is None


async def test_ambiguous_intent_uses_structured_skill_selection() -> None:
    model = TestModel(
        custom_output_args={
            "interaction_mode": "research",
            "is_follow_up": False,
            "selected_ids": ["company-valuation"],
            "confidence": 0.85,
            "resolved_question": "Value Apple Inc. (AAPL)",
            "retrieval_strategy": "hybrid",
        }
    )
    router = PydanticAIIntentRouter(model)

    route = await router.route(
        question="How attractive is it?",
        company_name="Apple Inc.",
        symbol="AAPL",
        locale="en-US",
        history=["user: Discuss valuation"],
    )

    assert route.analysis_skills == ["company-valuation"]
    assert route.retrieval_strategy == "hybrid"
    assert model.last_model_request_parameters is not None


async def test_answer_agent_uses_selected_skill_instructions() -> None:
    output = _answer_plan()
    model = TestModel(custom_output_args=output.model_dump(mode="json"))
    agent = PydanticAIAnswerAgent(model)

    result = await agent.create_plan(
        "What is Apple worth?",
        _evidence_pack(),
        locale="en-US",
        analysis_skills=["company-valuation"],
    )

    assert result.direct_conclusion.text == "Revenue grew."
    instructions = str(model.last_model_request_parameters)
    assert "company-valuation" in instructions
    assert "earnings-preview" not in instructions


async def test_answer_agent_records_request_local_usage() -> None:
    model = TestModel(custom_output_args=_answer_plan().model_dump(mode="json"))
    agent = PydanticAIAnswerAgent(model)
    metrics = RuntimeMetrics()
    begin_runtime_metrics(metrics)
    try:
        await agent.create_plan(
            "What is Apple worth?",
            _evidence_pack(),
            locale="en-US",
            analysis_skills=["company-valuation"],
        )
    finally:
        end_runtime_metrics()

    assert metrics.model_calls == 1
    assert metrics.validation_retries == 0
    assert metrics.prompt_bytes > 0


async def test_registry_catalog_is_lightweight() -> None:
    catalog = get_skill_registry().routing_catalog()

    assert "company-valuation" in catalog
    assert "!`python3" not in catalog
    assert len(catalog.encode()) < 12_000


@pytest.mark.parametrize(
    ("method", "expected_type"),
    [
        ("json_schema", "NativeOutput"),
        ("function_calling", "ToolOutput"),
        ("json_mode", "PromptedOutput"),
    ],
)
async def test_structured_output_method_maps_to_pydantic_mode(
    method: str,
    expected_type: str,
) -> None:
    router = PydanticAIIntentRouter(
        TestModel(),
        structured_output_method=method,  # type: ignore[arg-type]
    )

    assert type(router._agent.output_type).__name__ == expected_type


async def test_answer_uses_only_relevant_completed_skill_outputs() -> None:
    agent = PydanticAIAnswerAgent(
        TestModel(custom_output_args=_answer_plan().model_dump(mode="json"))
    )
    execution = SkillExecution(
        skill_id="company-valuation",
        available_inputs=("provider:filing", "provider:yahoo", "provider:web"),
        evidence_ids=(),
        duration_ms=0,
        status="completed",
    )

    result = await agent.create_plan(
        "当前估值倍数反映了什么预期？",
        _evidence_pack(),
        locale="zh-CN",
        analysis_skills=["company-valuation"],
        skill_executions=(execution,),
    )

    assert result.direct_conclusion.text == "Revenue grew."


async def test_answer_requires_missing_input_disclosure() -> None:
    agent = PydanticAIAnswerAgent(
        TestModel(custom_output_args=_answer_plan().model_dump(mode="json"))
    )
    execution = SkillExecution(
        skill_id="options-payoff",
        missing_inputs=("option_legs", "spot_price"),
        evidence_ids=(),
        duration_ms=0,
        status="unavailable",
    )

    with pytest.raises(AnswerProviderError):
        await agent.create_plan(
            "Analyze this option payoff",
            _evidence_pack(),
            locale="en-US",
            analysis_skills=["options-payoff"],
            skill_executions=(execution,),
        )


async def test_answer_drops_unsupported_evidence_ids_without_retry() -> None:
    output = _answer_plan().model_copy(deep=True)
    valid_id = _evidence_pack().records[0].candidate.evidence_id
    output.direct_conclusion.citation_ids = [valid_id, "invented-id"]
    output.key_evidence[0].citation_ids = ["invented-id"]
    output.sources = ["invented-id", valid_id]
    agent = PydanticAIAnswerAgent(
        TestModel(custom_output_args=output.model_dump(mode="json"))
    )

    result = await agent.create_plan(
        "What does the valuation imply?",
        _evidence_pack(),
        locale="en-US",
    )

    assert result.direct_conclusion.citation_ids == [valid_id]
    assert result.key_evidence[0].citation_ids == []
    assert result.sources == [valid_id]
    assert result.evidence_coverage == "partial"


async def test_answer_requires_every_short_horizon_scenario_label() -> None:
    incomplete = _answer_plan().model_copy(deep=True)
    incomplete.direct_conclusion.text = (
        "Ticker AAPL, units USD, observation period five days, realized volatility "
        "20%, Base ranges, provider limitations."
    )
    agent = PydanticAIAnswerAgent(
        TestModel(custom_output_args=incomplete.model_dump(mode="json"))
    )
    execution = SkillExecution(
        skill_id="yfinance-data",
        available_inputs=("provider:yahoo", "retrieval_time", "currency"),
        evidence_ids=(),
        duration_ms=0,
        status="completed",
    )

    with pytest.raises(AnswerProviderError):
        await agent.create_plan(
            "Forecast AAPL next week stock price",
            _evidence_pack(),
            locale="en-US",
            analysis_skills=["yfinance-data"],
            skill_executions=(execution,),
        )


async def test_answer_preserves_provider_400_diagnostics(monkeypatch) -> None:
    agent = PydanticAIAnswerAgent(TestModel())
    error = ModelHTTPError(
        400,
        "deepseek-v4-flash",
        {
            "error": {
                "message": "Invalid response format",
                "code": "invalid_request",
                "param": "response_format",
            }
        },
    )

    async def fail_run(*args, **kwargs):
        raise error

    monkeypatch.setattr(agent._agent, "run", fail_run)

    with pytest.raises(AnswerProviderError) as captured:
        await agent.create_plan(
            "What does the valuation imply?",
            _evidence_pack(),
            locale="en-US",
        )

    assert captured.value.model_id == "test"
    assert captured.value.category == "provider_http"
    assert captured.value.status_code == 400
    assert captured.value.provider_code == "invalid_request"
    assert captured.value.provider_param == "response_format"


async def test_answer_classifies_output_validation_reason(monkeypatch) -> None:
    agent = PydanticAIAnswerAgent(TestModel())
    try:
        raise ModelRetry("Unsupported evidence IDs: ['invented-id']")
    except ModelRetry as cause:
        validation_error = UnexpectedModelBehavior(
            "Exceeded maximum output retries (1)"
        )
        validation_error.__cause__ = cause

    async def fail_run(*args, **kwargs):
        raise validation_error

    monkeypatch.setattr(agent._agent, "run", fail_run)

    with pytest.raises(AnswerProviderError) as captured:
        await agent.create_plan(
            "What does the valuation imply?",
            _evidence_pack(),
            locale="en-US",
        )

    assert captured.value.category == "output_validation"
    assert captured.value.validation_reason == "unsupported_evidence_ids"


async def test_answer_classifies_schema_validation_reason(monkeypatch) -> None:
    agent = PydanticAIAnswerAgent(TestModel())
    from pydantic_ai.messages import RetryPromptPart

    retry = RetryPromptPart(
        content=[
            {
                "type": "missing",
                "loc": ("direct_conclusion",),
                "msg": "Field required",
                "input": {},
            }
        ],
        tool_name="return_research_answer",
    )
    try:
        raise ToolRetryError(retry)
    except ToolRetryError as cause:
        validation_error = UnexpectedModelBehavior(
            "Exceeded maximum output retries (1)"
        )
        validation_error.__cause__ = cause

    async def fail_run(*args, **kwargs):
        raise validation_error

    monkeypatch.setattr(agent._agent, "run", fail_run)

    with pytest.raises(AnswerProviderError) as captured:
        await agent.create_plan(
            "What does the valuation imply?",
            _evidence_pack(),
            locale="en-US",
        )

    assert captured.value.validation_reason == "schema_validation"
    assert captured.value.validation_detail == "missing@direct_conclusion"
