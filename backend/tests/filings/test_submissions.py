from copy import deepcopy

import pytest

from app.core.errors import DomainError
from app.filings.mapper import (
    is_earnings_release_filing,
    latest_10k,
    latest_annual_filing,
    latest_filing_evidence,
)


def test_latest_10k_ignores_amendments_and_other_forms(
    submissions: dict,
) -> None:
    filing = latest_10k("0000320193", submissions)

    assert filing.accession_number == "0000320193-25-000079"
    assert filing.form == "10-K"
    assert filing.source_url == (
        "https://www.sec.gov/Archives/edgar/data/320193/"
        "000032019325000079/aapl-20250927.htm"
    )


def test_latest_10k_raises_stable_error_for_empty_submissions() -> None:
    with pytest.raises(DomainError) as error:
        latest_10k("0000320193", {"filings": {"recent": {}}})

    assert error.value.code == "TEN_K_NOT_FOUND"
    assert error.value.status_code == 404


def test_latest_annual_filing_accepts_a_newer_20_f(submissions: dict) -> None:
    foreign_issuer = deepcopy(submissions)
    recent = foreign_issuer["filings"]["recent"]
    latest_index = recent["accessionNumber"].index("0000320193-25-000079")
    recent["form"][latest_index] = "20-F"

    filing = latest_annual_filing("0001577552", foreign_issuer)

    assert filing.accession_number == "0000320193-25-000079"
    assert filing.form == "20-F"


def test_latest_filing_evidence_adds_bounded_post_annual_updates() -> None:
    payload = {
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0001-26-000006",
                    "0001-26-000005",
                    "0001-26-000004",
                    "0001-26-000003",
                    "0001-26-000002",
                    "0001-25-000001",
                ],
                "filingDate": [
                    "2026-05-10",
                    "2026-05-01",
                    "2026-04-01",
                    "2026-03-01",
                    "2026-02-01",
                    "2025-10-31",
                ],
                "reportDate": [
                    "2026-05-10",
                    "2026-03-31",
                    "2026-04-01",
                    "2026-03-01",
                    "2026-02-01",
                    "2025-09-27",
                ],
                "form": ["8-K", "10-Q", "8-K", "8-K", "8-K", "10-K"],
                "primaryDocument": [
                    "current.htm",
                    "quarter.htm",
                    "immaterial.htm",
                    "earnings.htm",
                    "agreement.htm",
                    "annual.htm",
                ],
                "items": ["8.01", "", "3.01", "2.02,9.01", "1.01", ""],
            }
        }
    }

    references = latest_filing_evidence("0000000001", payload)

    assert [reference.form for reference in references] == [
        "10-K",
        "8-K",
        "8-K",
        "10-Q",
        "8-K",
    ]
    assert all(
        reference.primary_document != "immaterial.htm" for reference in references
    )
    earnings = [
        reference for reference in references if is_earnings_release_filing(reference)
    ]
    assert [reference.primary_document for reference in earnings] == ["earnings.htm"]


def test_current_report_budget_preserves_latest_earnings_release() -> None:
    documents = [f"current-{index}.htm" for index in range(5)]
    payload = {
        "filings": {
            "recent": {
                "accessionNumber": [
                    *(f"0001-26-00000{index}" for index in range(1, 6)),
                    "0001-25-000001",
                ],
                "filingDate": [
                    "2026-05-05",
                    "2026-05-04",
                    "2026-05-03",
                    "2026-05-02",
                    "2026-02-01",
                    "2025-10-31",
                ],
                "reportDate": [
                    "2026-05-05",
                    "2026-05-04",
                    "2026-05-03",
                    "2026-05-02",
                    "2026-02-01",
                    "2025-09-27",
                ],
                "form": ["8-K", "8-K", "8-K", "8-K", "8-K", "10-K"],
                "primaryDocument": [*documents, "annual.htm"],
                "items": ["8.01", "5.02", "1.01", "7.01", "2.02", ""],
            }
        }
    }

    references = latest_filing_evidence("0000000001", payload)
    current = [reference for reference in references if reference.form == "8-K"]

    assert len(current) == 4
    assert any(is_earnings_release_filing(reference) for reference in current)
