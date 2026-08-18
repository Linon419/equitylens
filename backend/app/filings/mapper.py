from datetime import UTC, datetime
from typing import Any

from app.core.errors import DomainError
from app.providers.sec import FilingReference

ARCHIVE_URL = (
    "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
)
ANNUAL_FILING_FORMS = frozenset({"10-K", "20-F"})
INCREMENTAL_FILING_FORMS = frozenset({"10-Q", "8-K", "6-K"})
_MATERIAL_8K_ITEMS = frozenset(
    {"1.01", "2.01", "2.02", "2.05", "2.06", "5.02", "7.01", "8.01", "9.01"}
)
_MAX_QUARTERLY_FILINGS = 3
_MAX_CURRENT_REPORTS = 4


def latest_10k(cik: str, payload: dict[str, Any]) -> FilingReference:
    return _latest_filing(
        cik,
        payload,
        forms=frozenset({"10-K"}),
        missing_code="TEN_K_NOT_FOUND",
    )


def latest_annual_filing(cik: str, payload: dict[str, Any]) -> FilingReference:
    return _latest_filing(
        cik,
        payload,
        forms=ANNUAL_FILING_FORMS,
        missing_code="ANNUAL_FILING_NOT_FOUND",
    )


def latest_filing_evidence(
    cik: str,
    payload: dict[str, Any],
) -> tuple[FilingReference, ...]:
    annual = latest_annual_filing(cik, payload)
    incremental = [
        filing
        for filing in _filing_references(cik, payload, INCREMENTAL_FILING_FORMS)
        if filing.filed_at >= annual.filed_at
    ]
    quarterly = sorted(
        (filing for filing in incremental if filing.form == "10-Q"),
        key=lambda filing: filing.filed_at,
        reverse=True,
    )[:_MAX_QUARTERLY_FILINGS]
    current_candidates = sorted(
        (
            filing
            for filing in incremental
            if filing.form in {"8-K", "6-K"} and _material_current_report(filing)
        ),
        key=lambda filing: filing.filed_at,
        reverse=True,
    )
    current = _select_current_reports(current_candidates)
    selected = {filing.accession_number: filing for filing in [*quarterly, *current]}
    return (
        annual,
        *sorted(selected.values(), key=lambda filing: filing.filed_at),
    )


def is_earnings_release_filing(reference: FilingReference) -> bool:
    return reference.form == "8-K" and "2.02" in reference.items


def _latest_filing(
    cik: str,
    payload: dict[str, Any],
    *,
    forms: frozenset[str],
    missing_code: str,
) -> FilingReference:
    references = _filing_references(cik, payload, forms)
    if not references:
        raise DomainError(missing_code, 404)
    return max(
        references,
        key=lambda filing: (filing.filed_at, filing.form == "10-K"),
    )


def _filing_references(
    cik: str,
    payload: dict[str, Any],
    forms: frozenset[str],
) -> list[FilingReference]:
    recent = payload.get("filings", {}).get("recent", {})
    if not isinstance(recent, dict):
        return []
    names = (
        "accessionNumber",
        "filingDate",
        "reportDate",
        "form",
        "primaryDocument",
    )
    columns = {name: recent.get(name, []) for name in names}
    if not all(isinstance(values, list) for values in columns.values()):
        raise DomainError("SEC_SUBMISSIONS_INVALID", 502)
    row_count = min((len(values) for values in columns.values()), default=0)
    items = recent.get("items")
    if not isinstance(items, list):
        items = [""] * row_count
    references: list[FilingReference] = []
    for index in range(row_count):
        row = {name: values[index] for name, values in columns.items()}
        row["items"] = items[index] if index < len(items) else ""
        if row["form"] not in forms:
            continue
        reference = _to_reference(cik, row)
        if reference is not None:
            references.append(reference)
    return references


def _to_reference(
    cik: str,
    row: dict[str, Any],
) -> FilingReference | None:
    try:
        numeric_cik = str(int(cik))
        accession_number = str(row["accessionNumber"])
        compact_accession = accession_number.replace("-", "")
        primary_document = str(row["primaryDocument"])
        filed_at = datetime.fromisoformat(str(row["filingDate"])).replace(
            tzinfo=UTC
        )
        report_date = str(row["reportDate"])
        form = str(row["form"])
        items = tuple(
            item.strip()
            for item in str(row.get("items") or "").split(",")
            if item.strip()
        )
    except (KeyError, TypeError, ValueError):
        return None
    return FilingReference(
        accession_number=accession_number,
        form=form,
        filed_at=filed_at,
        report_date=report_date,
        primary_document=primary_document,
        source_url=ARCHIVE_URL.format(
            cik=numeric_cik,
            accession=compact_accession,
            document=primary_document,
        ),
        items=items,
    )


def _material_current_report(reference: FilingReference) -> bool:
    if reference.form == "6-K" or not reference.items:
        return True
    return bool(_MATERIAL_8K_ITEMS.intersection(reference.items))


def _select_current_reports(
    candidates: list[FilingReference],
) -> list[FilingReference]:
    selected = candidates[:_MAX_CURRENT_REPORTS]
    latest_earnings = next(
        (filing for filing in candidates if is_earnings_release_filing(filing)),
        None,
    )
    if latest_earnings is None or latest_earnings in selected:
        return selected
    if len(selected) == _MAX_CURRENT_REPORTS:
        selected[-1] = latest_earnings
    else:
        selected.append(latest_earnings)
    return selected
