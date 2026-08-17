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
    source = _scenario_source(evidence.records)
    if source is None:
        return plan
    record, payload = source
    sepa_source = _skill_source(evidence.records, "sepa-strategy")
    if price_scenario_contract_satisfied(plan, evidence):
        return plan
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
    conclusion, basis = _scenario_points(
        scenario,
        payload.get("quote", {}),
        symbol=evidence.symbol,
        locale=locale,
        sepa_payload=sepa_source[1] if sepa_source is not None else None,
    )
    evidence_id = record.candidate.evidence_id
    citation_ids = [evidence_id]
    if sepa_source is not None:
        citation_ids.append(sepa_source[0].candidate.evidence_id)
    conclusion = conclusion.model_copy(update={"citation_ids": [evidence_id]})
    basis = basis.model_copy(update={"citation_ids": citation_ids})
    sources = list(dict.fromkeys([*citation_ids, *plan.sources]))
    return plan.model_copy(
        update={
            "direct_conclusion": conclusion,
            "key_evidence": [basis, *plan.key_evidence][:8],
            "sources": sources[:24],
        }
    )


def price_scenario_contract_satisfied(
    plan: ResearchAnswerPlan,
    evidence: AnswerEvidencePack,
) -> bool:
    text = " ".join(
        [plan.direct_conclusion.text, *(point.text for point in plan.key_evidence)]
    ).casefold()
    scenario_labels_present = all(
        any(label in text for label in labels) for labels in _SCENARIO_LABELS
    )
    contract_labels = (
        "ticker",
        "units",
        "observation period",
        "realized volatility",
        "bull/base/bear ranges",
        "provider limitations",
    )
    price_contract_present = scenario_labels_present and all(
        label in text for label in contract_labels
    )
    sepa_labels = ("trend conditions", "pivot", "buy zone", "stop scenario")
    require_sepa = _skill_source(evidence.records, "sepa-strategy") is not None
    return price_contract_present and (
        not require_sepa or all(label in text for label in sepa_labels)
    )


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
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            continue
        scenario = data.get("short_horizon_scenario")
        if isinstance(scenario, dict) and scenario.get("bull_range"):
            return record, data
    return None


def _skill_source(
    records: list[ApprovedEvidenceRecord],
    skill_id: str,
) -> tuple[ApprovedEvidenceRecord, dict[str, Any]] | None:
    for record in records:
        if not (record.candidate.source_id or "").startswith(f"{skill_id}:"):
            continue
        try:
            payload = json.loads(record.source_text)
        except (TypeError, json.JSONDecodeError):
            continue
        data = payload.get("data", payload)
        if isinstance(data, dict):
            return record, data
    return None


def _scenario_points(
    scenario: dict[str, Any],
    quote: dict[str, Any],
    *,
    symbol: str,
    locale: Literal["en-US", "zh-CN"],
    sepa_payload: dict[str, Any] | None,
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
            f"Ticker: {symbol}；units: {currency}；当前价为 {current:.2f}。"
            f"未来 {horizon} 个交易日的统计情景区间：Bull range（乐观）"
            f"{bull}；Base range（基准）{base}；Bear range（悲观）{bear}。"
            "Bull/Base/Bear ranges；confidence: low；这些区间用于表达短期波动范围。"
        )
        basis = (
            f"observation period（观察期）: 最近 {scenario['lookback_sessions']} 个"
            "交易日；区间基于平均日收益率与 realized volatility（已实现波动率）"
            f"计算，日波动率为 {volatility:.2f}%。provider limitations（数据源局限）："
            "Yahoo Finance 数据可能延迟、缺失或修订，统计区间不构成确定性预测。"
        )
    else:
        conclusion = (
            f"Ticker: {symbol}; units: {currency}; current price: {current:.2f}. "
            f"Statistical ranges for the next {horizon} trading sessions are Bull "
            f"range {bull}, Base range {base}, and Bear range {bear}. Confidence is "
            "low; Bull/Base/Bear ranges express short-term volatility."
        )
        basis = (
            f"Observation period: the last {scenario['lookback_sessions']} sessions. "
            f"The ranges use mean daily return and realized volatility; daily "
            f"volatility is {volatility:.2f}%. Provider limitations: Yahoo Finance "
            "data may be delayed, incomplete, or revised, and the statistical ranges "
            "are not a deterministic forecast."
        )
    technical = _sepa_contract_text(sepa_payload, bear, locale)
    if technical:
        basis = f"{basis} {technical}"
    return AnswerPoint(text=conclusion, inference=True), AnswerPoint(
        text=basis,
        inference=True,
    )


def _range(values: list[float]) -> str:
    return f"{values[0]:.2f}-{values[1]:.2f}"


def _sepa_contract_text(
    payload: dict[str, Any] | None,
    bear_range: str,
    locale: Literal["en-US", "zh-CN"],
) -> str:
    if payload is None:
        return ""
    conditions = payload.get("trend_template")
    values = list(conditions.values()) if isinstance(conditions, dict) else []
    observed = [value for value in values if isinstance(value, bool)]
    passed = sum(observed)
    score = f"{passed}/{len(observed)}" if observed else "unavailable"
    if locale == "zh-CN":
        return (
            f"Trend conditions（趋势条件）满足 {score}；Pivot 与 buy zone（枢轴与"
            "买入区）尚未由现有形态数据确认；stop scenario（止损情景）可参考跌破 "
            f"Bear range 下沿 {bear_range.split('-', maxsplit=1)[0]}；confidence: low。"
        )
    return (
        f"Trend conditions pass {score}. The current pattern data does not confirm a "
        "Pivot or buy zone. A stop scenario can reference a break below the Bear "
        f"range floor of {bear_range.split('-', maxsplit=1)[0]}; confidence is low."
    )
