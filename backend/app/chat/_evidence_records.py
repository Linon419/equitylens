import json
import re
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urlsplit

from app.chat.market.market_analysis_skills import requires_recent_news
from app.chat.schemas import ApprovedEvidenceRecord, EvidenceCandidate
from app.chat.skills.contracts import SkillExecution
from app.chat.web.web_search import SelectedWebPage
from app.models.research_model import Filing
from app.quota.identity import RequestPrincipal

SECTION_HEADING_HINTS: tuple[tuple[str, str], ...] = (
    (r"\brisk factor|\brisks?\b|风险", "risk factor"),
    (r"\bmd&a\b|management'?s discussion|管理层讨论", "management"),
    (r"\bbusiness\b|business model|主营|业务", "business"),
    (r"\blegal proceeding|litigation|诉讼", "legal proceeding"),
    (r"\bproperti|facilit|物业|设施", "propert"),
    (r"\bcontrols and procedures|internal control|内部控制", "controls"),
)

CURRENT_WEB_MARKERS = (
    "current",
    "currently",
    "latest",
    "recent",
    "today",
    "now",
    "当前",
    "目前",
    "最新",
    "近期",
    "今天",
    "tomorrow",
    "next week",
    "coming week",
    "short term",
    "明天",
    "下周",
    "未来一周",
    "短期",
)
EXTERNAL_WEB_MARKERS = (
    "supplier",
    "customer",
    "competitor",
    "industry",
    "regulatory",
    "regulation",
    "market share",
    "news",
    "supply chain",
    "供应商",
    "客户",
    "竞争",
    "行业",
    "监管",
    "市场份额",
    "新闻",
    "产业链",
    "上游",
    "下游",
    "price target",
    "forecast",
    "预测",
    "预估",
    "走势",
)

EXCERPT_STOPWORDS = {
    "about",
    "came",
    "from",
    "how",
    "much",
    "that",
    "the",
    "this",
    "what",
    "when",
    "where",
    "which",
    "with",
}


def filing_record(
    company,
    filing: Filing,
    chunk,
    question: str,
    retrieved_at: datetime,
) -> ApprovedEvidenceRecord:
    excerpt = relevant_excerpt(chunk.text, question, limit=600)
    candidate = EvidenceCandidate(
        evidence_id=f"filing:{chunk.id}",
        source_kind="filing",
        source_id=str(chunk.id),
        title=f"{company.symbol} {filing.form} · {chunk.heading}",
        source_url=chunk.source_url,
        source_anchor=chunk.source_anchor,
        excerpt=excerpt,
        published_at=datetime.combine(filing.filed_at, time.min, tzinfo=UTC),
        retrieved_at=retrieved_at,
        source_tier="primary",
        verification="verified",
        attributes={
            "filing_id": str(filing.id),
            "filing_form": filing.form,
            "fiscal_period": filing.fiscal_period,
        },
    )
    return ApprovedEvidenceRecord(
        company_id=company.id,
        candidate=candidate,
        source_text=chunk.text,
    )


def web_search_needed(
    internal,
    question: str,
    skill_executions: tuple[SkillExecution, ...] = (),
    *,
    now: datetime | None = None,
) -> bool:
    if requires_recent_news(question):
        return not has_fresh_recent_news(
            internal.records,
            now=now or datetime.now(UTC),
        )
    if skill_executions:
        if all(execution.status == "completed" for execution in skill_executions):
            return False
        searchable_missing = {
            item
            for execution in skill_executions
            for item in execution.missing_inputs
            if item != "option_legs"
        }
        if searchable_missing:
            return True
    if internal.coverage == "complete" and internal.records:
        return False
    normalized = question.casefold()
    if any(marker in normalized for marker in CURRENT_WEB_MARKERS):
        return True
    if any(marker in normalized for marker in EXTERNAL_WEB_MARKERS):
        return True
    if internal.coverage == "insufficient" or not internal.records:
        return True
    return not any(
        record.candidate.source_kind in {"filing", "financial"}
        for record in internal.records
    )


def has_fresh_recent_news(
    records: list[ApprovedEvidenceRecord],
    *,
    now: datetime,
) -> bool:
    freshness_cutoff = now.astimezone(UTC) - timedelta(hours=48)
    for record in records:
        if record.candidate.source_kind != "financial":
            continue
        try:
            payload = json.loads(record.source_text)
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            continue
        news = payload["data"].get("recent_news", [])
        if not isinstance(news, list) or not news:
            continue
        dated_items = [
            published
            for item in news
            if isinstance(item, dict)
            and (published := parse_timestamp(item.get("published_at"))) is not None
        ]
        if any(published >= freshness_cutoff for published in dated_items):
            return True
        if not dated_items and record.candidate.retrieved_at >= freshness_cutoff:
            return True
    return False


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def section_record(
    company,
    filing: Filing,
    section,
    question: str,
    retrieved_at: datetime,
) -> ApprovedEvidenceRecord:
    """Whole-section evidence for the agent's ``section_read`` strategy.

    The excerpt stays bounded for prompt budget while ``source_text`` keeps the
    full section so citation binding can quote any part of it.
    """
    text = section.text.strip()
    candidate = EvidenceCandidate(
        evidence_id=f"filing-section:{section.id}",
        source_kind="filing",
        source_id=str(section.id),
        title=f"{company.symbol} {filing.form} · {section.heading}",
        source_url=filing.source_url,
        source_anchor=section.source_anchor,
        excerpt=relevant_excerpt(text, question, limit=600),
        published_at=datetime.combine(filing.filed_at, time.min, tzinfo=UTC),
        retrieved_at=retrieved_at,
        source_tier="primary",
        verification="verified",
        attributes={
            "filing_id": str(filing.id),
            "filing_form": filing.form,
            "fiscal_period": filing.fiscal_period,
            "retrieval": "section_read",
        },
    )
    return ApprovedEvidenceRecord(
        company_id=company.id,
        candidate=candidate,
        source_text=text,
    )


def section_headings(question: str, context_labels: list[str]) -> list[str]:
    """Filing item headings the question or selected context names explicitly."""
    haystack = " ".join([question, *context_labels]).lower()
    return [
        heading
        for pattern, heading in SECTION_HEADING_HINTS
        if re.search(pattern, haystack)
    ]


def evidence_filings(repository, company_id: int) -> list[Filing]:
    loader = getattr(repository, "evidence_filings", None)
    if loader is not None:
        return list(loader(company_id))
    filing = repository.latest_filing(company_id)
    return [filing] if filing is not None else []


def current_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in CURRENT_WEB_MARKERS)


def web_record(page: SelectedWebPage, question: str) -> ApprovedEvidenceRecord:
    excerpt = relevant_excerpt(page.body_text, question, limit=600)
    candidate = EvidenceCandidate(
        evidence_id=f"web:{page.result_id}",
        source_kind="web",
        source_id=page.result_id,
        title=page.title,
        source_url=page.url,
        source_anchor=None,
        excerpt=excerpt,
        published_at=page.published_at,
        retrieved_at=page.retrieved_at,
        source_tier=page.source_tier,
        verification="verified",
        attributes={"artifact_sha256": page.artifact.artifact_sha256},
    )
    return ApprovedEvidenceRecord(
        company_id=None,
        candidate=candidate,
        source_text=page.body_text,
    )


def relevant_excerpt(body: str, question: str, *, limit: int) -> str:
    normalized = " ".join(body.split())
    if len(normalized) <= limit:
        return normalized

    english_terms = {
        term.casefold()
        for term in re.findall(r"[A-Za-z][A-Za-z0-9.-]{2,}", question)
        if term.casefold() not in EXCERPT_STOPWORDS
    }
    chinese_terms = {
        phrase[start : start + size]
        for phrase in re.findall(r"[\u4e00-\u9fff]{2,}", question)
        for size in range(min(6, len(phrase)), 1, -1)
        for start in range(len(phrase) - size + 1)
    }
    terms = english_terms | chinese_terms
    lower = normalized.casefold()
    matches = [(len(term), lower.find(term)) for term in terms if lower.find(term) >= 0]
    anchor = max(matches, default=(0, 0), key=lambda match: (match[0], -match[1]))[1]
    start = max(0, anchor - min(80, limit // 4))
    if start:
        next_space = normalized.find(" ", start, min(len(normalized), start + 40))
        if next_space >= 0:
            start = next_space + 1
    end = min(len(normalized), start + limit)
    if end < len(normalized):
        last_space = normalized.rfind(" ", max(start, end - 40), end)
        if last_space > start:
            end = last_space
    return normalized[start:end].strip()


def official_hosts(records: list[ApprovedEvidenceRecord]) -> tuple[str, ...]:
    hosts: list[str] = []
    for record in records:
        if record.candidate.source_tier != "primary":
            continue
        host = urlsplit(record.candidate.source_url).hostname
        if host and not host.endswith("sec.gov"):
            hosts.append(host.casefold())
    return tuple(dict.fromkeys(hosts))


def principal_scope(principal: RequestPrincipal) -> str:
    if principal.principal_type == "user" and principal.user_id is not None:
        return f"user-{principal.user_id}"
    return f"guest-{principal.principal_hash[:32]}"


def filing_question(question: str) -> bool:
    return (
        re.search(
            r"\b(10-k|20-f|filing|revenue|margin|cash flow|income|balance sheet)\b|"
            r"财报|营收|利润|毛利率|现金流|资产负债",
            question,
            re.IGNORECASE,
        )
        is not None
    )


def gap_is_relevant(resource: str, question: str) -> bool:
    patterns = {
        "market": r"\b(price|valuation|p/e|pe ratio|market cap)\b|股价|估值|市盈率",
        "financials": (
            r"\b(revenue|margin|profit|cash flow|eps)\b|营收|利润|现金流|毛利率"
        ),
        "filing_text": r"\b(10-k|20-f|filing|annual report)\b|财报|年报",
        "filing_index": r"\b(10-k|20-f|filing|annual report)\b|财报|年报",
        "supply_chain_graph": (
            r"\b(supply chain|supplier|customer|upstream|downstream)\b|"
            r"产业链|供应商|客户|上游|下游"
        ),
    }
    pattern = patterns.get(resource)
    return (
        pattern is not None and re.search(pattern, question, re.IGNORECASE) is not None
    )
