from sqlalchemy import case
from sqlmodel import Session, select

from app.filings.mapper import ANNUAL_FILING_FORMS, INCREMENTAL_FILING_FORMS
from app.models.research_model import Filing

_MAX_QUARTERLY_FILINGS = 3
_MAX_CURRENT_REPORTS = 4


def filing_evidence_set(session: Session, company_id: int) -> list[Filing]:
    annual = session.exec(
        select(Filing)
        .where(
            Filing.company_id == company_id,
            Filing.form.in_(ANNUAL_FILING_FORMS),
        )
        .order_by(
            Filing.filed_at.desc(),
            case((Filing.form == "10-K", 1), else_=0).desc(),
            Filing.id.desc(),
        )
    ).first()
    if annual is None:
        return []
    incremental = list(
        session.exec(
            select(Filing)
            .where(
                Filing.company_id == company_id,
                Filing.form.in_(INCREMENTAL_FILING_FORMS),
                Filing.filed_at >= annual.filed_at,
            )
            .order_by(Filing.filed_at.desc(), Filing.id.desc())
        ).all()
    )
    quarterly = [
        filing for filing in incremental if filing.form == "10-Q"
    ][:_MAX_QUARTERLY_FILINGS]
    current = [
        filing for filing in incremental if filing.form in {"8-K", "6-K"}
    ][:_MAX_CURRENT_REPORTS]
    updates = sorted([*quarterly, *current], key=lambda filing: filing.filed_at)
    return [annual, *updates]
