import json
from datetime import UTC, datetime

import pytest

from app.chat.schemas import (
    AnswerEvidencePack,
    ApprovedEvidenceRecord,
    EvidenceCandidate,
)
from app.chat.skills.executor import DeterministicSkillExecutor, _is_substantive


def _record(
    *, skill: str, payload: dict, source_kind: str = "financial"
) -> ApprovedEvidenceRecord:
    source_text = payload
    if source_kind == "financial":
        source_text = {
            "provider": "Yahoo Finance via yfinance",
            "skill": skill,
            "symbol": "AAPL",
            "retrieved_at": "2026-08-17T00:00:00+00:00",
            "data": payload,
        }
    return ApprovedEvidenceRecord(
        company_id=1,
        candidate=EvidenceCandidate(
            evidence_id=f"{source_kind}:{skill}",
            source_kind=source_kind,
            source_id=f"{skill}:AAPL",
            title=skill,
            source_url="https://example.com/source",
            source_anchor=skill,
            excerpt="Approved data",
            published_at=None,
            retrieved_at=datetime.now(UTC),
            source_tier="trusted_secondary",
            verification="supporting",
            attributes={"provider": "yfinance", "analysis_skill": skill},
        ),
        source_text=json.dumps(source_text),
    )


def _pack(records: list[ApprovedEvidenceRecord]) -> AnswerEvidencePack:
    return AnswerEvidencePack(
        company_id=1,
        company_name="Apple Inc.",
        symbol="AAPL",
        records=records,
        evidence_gaps=[],
        web_search_used=False,
    )


def test_executor_reports_complete_declared_inputs() -> None:
    evidence = _pack(
        [
            _record(
                skill="yfinance-data",
                payload={"quote": {"currency": "USD"}},
            )
        ]
    )

    execution = DeterministicSkillExecutor().evaluate(
        ["yfinance-data", "yfinance-data"], evidence
    )

    assert len(execution) == 1
    assert execution[0].status == "completed"
    assert execution[0].missing_inputs == ()


def test_executor_reports_missing_inputs_explicitly() -> None:
    evidence = _pack([_record(skill="stock-liquidity", payload={"price_history": []})])

    execution = DeterministicSkillExecutor().evaluate(["stock-liquidity"], evidence)[0]

    assert execution.status == "partial"
    assert "bid_ask" in execution.missing_inputs
    assert "volume_history" in execution.missing_inputs


@pytest.mark.parametrize(
    ("skill", "payload", "extra_records", "expected_missing"),
    [
        (
            "company-valuation",
            {
                "quote": {"currentPrice": 100, "sharesOutstanding": 1_000},
                "annual_income": [{"Total Revenue": 500}],
            },
            ["filing"],
            (),
        ),
        (
            "earnings-preview",
            {
                "calendar": {"Earnings Date": "2026-10-29"},
                "earnings_estimates": [{"avg": 2.1}],
                "earnings_history": [{"surprisePercent": 1.2}],
            },
            [],
            (),
        ),
        (
            "earnings-recap",
            {
                "earnings_dates": [{"Reported EPS": 2.2, "EPS Estimate": 2.1}],
                "recent_price_history": [{"Close": 100}],
            },
            ["filing"],
            (),
        ),
        (
            "estimate-analysis",
            {
                "earnings_estimates": [{"avg": 2.1}],
                "revenue_estimates": [{"avg": 10_000}],
                "eps_revisions": [{"upLast30days": 4}],
            },
            [],
            (),
        ),
        (
            "etf-premium",
            {"quote": {"currentPrice": 100, "navPrice": 99, "bid": 99.9, "ask": 100.1}},
            [],
            (),
        ),
        (
            "options-payoff",
            {"quote": {"currentPrice": 0}, "required_user_inputs": ["legs"]},
            [],
            ("option_legs",),
        ),
        (
            "sepa-strategy",
            {"observation_counts": {"price_history": 500, "volume_history": 500}},
            [],
            (),
        ),
        (
            "stock-correlation",
            {"pairs": [{"comparison_symbol": "MSFT", "observations": 250}]},
            [],
            (),
        ),
        (
            "stock-liquidity",
            {
                "quote": {"bid": 99.9, "ask": 100.1},
                "observation_counts": {"price_history": 120, "volume_history": 120},
            },
            [],
            (),
        ),
    ],
)
def test_executor_maps_real_yahoo_payload_fields(
    skill: str,
    payload: dict,
    extra_records: list[str],
    expected_missing: tuple[str, ...],
) -> None:
    records = [_record(skill=skill, payload=payload)]
    records.extend(
        _record(skill=skill, payload={}, source_kind=kind) for kind in extra_records
    )

    execution = DeterministicSkillExecutor().evaluate([skill], _pack(records))[0]

    assert execution.missing_inputs == expected_missing
    assert execution.status == ("partial" if expected_missing else "completed")


def test_executor_rejects_empty_payload_values_and_incomplete_bid_ask() -> None:
    records = [
        _record(
            skill="yfinance-data",
            payload={"quote": {"currency": ""}},
        ),
        _record(
            skill="stock-liquidity",
            payload={
                "quote": {"bid": 100, "ask": None},
                "observation_counts": {"price_history": 0, "volume_history": 0},
            },
        ),
    ]

    yfinance, liquidity = DeterministicSkillExecutor().evaluate(
        ["yfinance-data", "stock-liquidity"], _pack(records)
    )

    assert yfinance.missing_inputs == ("currency",)
    assert set(liquidity.missing_inputs) == {
        "bid_ask",
        "price_history",
        "volume_history",
    }


def test_substantive_values_preserve_zero_and_false_only() -> None:
    assert _is_substantive(0)
    assert _is_substantive(False)
    assert not any(_is_substantive(value) for value in (None, "", [], {}))


def test_executor_marks_skill_unavailable_without_provider_evidence() -> None:
    execution = DeterministicSkillExecutor().evaluate(["options-payoff"], _pack([]))[0]

    assert execution.status == "unavailable"
    assert "provider:yahoo" in execution.missing_inputs
