import json
from datetime import UTC, datetime

from app.chat.schemas import (
    AnswerEvidencePack,
    ApprovedEvidenceRecord,
    EvidenceCandidate,
)
from app.chat.skills.executor import DeterministicSkillExecutor


def _record(
    *, skill: str, payload: dict, source_kind: str = "financial"
) -> ApprovedEvidenceRecord:
    return ApprovedEvidenceRecord(
        company_id=1,
        candidate=EvidenceCandidate(
            evidence_id=f"{source_kind}:{skill}",
            source_kind=source_kind,
            source_id=skill,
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
        source_text=json.dumps(payload),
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
                payload={"retrieval_time": "now", "currency": "USD"},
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
    evidence = _pack(
        [_record(skill="stock-liquidity", payload={"price_history": []})]
    )

    execution = DeterministicSkillExecutor().evaluate(
        ["stock-liquidity"], evidence
    )[0]

    assert execution.status == "partial"
    assert "bid_ask" in execution.missing_inputs
    assert "volume_history" in execution.missing_inputs


def test_executor_marks_skill_unavailable_without_provider_evidence() -> None:
    execution = DeterministicSkillExecutor().evaluate(
        ["options-payoff"], _pack([])
    )[0]

    assert execution.status == "unavailable"
    assert "provider:yahoo" in execution.missing_inputs
