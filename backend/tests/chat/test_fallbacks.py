import pytest

from app.chat.fallbacks import DeterministicCompanyRouter


@pytest.mark.asyncio
async def test_company_router_sends_short_profit_question_to_research() -> None:
    result = await DeterministicCompanyRouter().route(
        question="主要盈利靠什么？",
        company_name="Lumentum Holdings Inc.",
        symbol="LITE",
        locale="zh-CN",
        history=[],
    )

    assert result.interaction_mode == "research"
    assert result.retrieval_strategy == "section_read"
    assert result.resolved_question == (
        "Lumentum Holdings Inc. (LITE): 主要盈利靠什么？"
    )


@pytest.mark.asyncio
async def test_company_router_defaults_ambiguous_input_to_research() -> None:
    result = await DeterministicCompanyRouter().route(
        question="怎么看？",
        company_name="Lumentum Holdings Inc.",
        symbol="LITE",
        locale="zh-CN",
        history=["user: 分析一下近期财报"],
    )

    assert result.interaction_mode == "research"
    assert result.is_follow_up is True
    assert result.retrieval_strategy == "targeted_search"


@pytest.mark.asyncio
async def test_company_router_keeps_exact_greeting_fast_path() -> None:
    result = await DeterministicCompanyRouter().route(
        question="你好",
        company_name="Lumentum Holdings Inc.",
        symbol="LITE",
        locale="zh-CN",
        history=[],
    )

    assert result.interaction_mode == "conversation"
    assert result.response is not None
