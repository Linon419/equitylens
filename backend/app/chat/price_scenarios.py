import json
from typing import Any, Literal

from app.chat.schemas import (
    AnswerEvidencePack,
    AnswerPoint,
    ApprovedEvidenceRecord,
    ResearchAnswerPlan,
)

_SCENARIO_LABELS = (
    ("bull", "optimistic", "upside", "乐观", "上行"),
    ("base", "baseline", "neutral", "基准", "中性"),
    ("bear", "pessimistic", "downside", "悲观", "下行"),
)


def ensure_price_scenario_answer(
    plan: ResearchAnswerPlan,
    evidence: AnswerEvidencePack,
    *,
    locale: Literal["en-US", "zh-CN"],
) -> ResearchAnswerPlan:
    if _contains_three_scenarios(plan):
        return plan
    source = _scenario_source(evidence.records)
    if source is None:
        return plan
    record, payload = source
    scenario = payload["short_horizon_scenario"]
    if not all(
        key in scenario
        for key in (
            "current_price",
            "bull_range",
            "base_range",
            "bear_range",
            "daily_realized_volatility_percent",
            "horizon_sessions",
            "lookback_sessions",
        )
    ):
        return plan
    conclusion, basis = _scenario_points(scenario, payload.get("quote", {}), locale)
    evidence_id = record.candidate.evidence_id
    conclusion = conclusion.model_copy(update={"citation_ids": [evidence_id]})
    basis = basis.model_copy(update={"citation_ids": [evidence_id]})
    sources = list(dict.fromkeys([evidence_id, *plan.sources]))
    return plan.model_copy(
        update={
            "direct_conclusion": conclusion,
            "key_evidence": [basis, *plan.key_evidence][:8],
            "sources": sources[:24],
        }
    )


def _contains_three_scenarios(plan: ResearchAnswerPlan) -> bool:
    text = " ".join(
        [plan.direct_conclusion.text, *(point.text for point in plan.key_evidence)]
    ).casefold()
    return all(any(label in text for label in labels) for labels in _SCENARIO_LABELS)


def _scenario_source(
    records: list[ApprovedEvidenceRecord],
) -> tuple[ApprovedEvidenceRecord, dict[str, Any]] | None:
    for record in records:
        if not (record.candidate.source_id or "").startswith("yfinance-data:"):
            continue
        try:
            payload = json.loads(record.source_text)
        except (TypeError, json.JSONDecodeError):
            continue
        scenario = payload.get("short_horizon_scenario")
        if isinstance(scenario, dict) and scenario.get("bull_range"):
            return record, payload
    return None


def _scenario_points(
    scenario: dict[str, Any],
    quote: dict[str, Any],
    locale: Literal["en-US", "zh-CN"],
) -> tuple[AnswerPoint, AnswerPoint]:
    currency = quote.get("currency") or "USD"
    current = scenario["current_price"]
    bull = _range(scenario["bull_range"])
    base = _range(scenario["base_range"])
    bear = _range(scenario["bear_range"])
    volatility = scenario["daily_realized_volatility_percent"]
    horizon = scenario["horizon_sessions"]
    if locale == "zh-CN":
        conclusion = (
            f"当前价为 {current:.2f} {currency}。未来 {horizon} 个交易日的"
            "统计情景区间："
            f"乐观 {bull} {currency}；基准 {base} {currency}；悲观 {bear} {currency}。"
            "置信度为低，区间用于表达短期波动范围。"
        )
        basis = (
            f"区间基于最近 {scenario['lookback_sessions']} 个交易日的平均日收益率和"
            f"已实现波动率计算；日波动率为 {volatility:.2f}%。"
        )
    else:
        conclusion = (
            f"The current price is {current:.2f} {currency}. Statistical ranges for "
            f"the next {horizon} trading sessions are Bull {bull} {currency}, Base "
            f"{base} {currency}, and Bear {bear} {currency}. Confidence is low; the "
            "ranges express short-term volatility."
        )
        basis = (
            f"The ranges use mean daily return and realized volatility over the last "
            f"{scenario['lookback_sessions']} sessions; daily volatility is "
            f"{volatility:.2f}%."
        )
    return AnswerPoint(text=conclusion, inference=True), AnswerPoint(
        text=basis,
        inference=True,
    )


def _range(values: list[float]) -> str:
    return f"{values[0]:.2f}-{values[1]:.2f}"
