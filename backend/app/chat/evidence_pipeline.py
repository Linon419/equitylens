import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urlsplit
from uuid import UUID

from loguru import logger

from app.chat.agent.intents import RetrievalStrategy
from app.chat.context.structured_repository import SqlStructuredContextRepository
from app.chat.contracts import MarketAnalysisProvider
from app.chat.market.market_analysis_skills import (
    MarketAnalysisSkill,
    requires_recent_news,
)
from app.chat.orchestrator import PreparedAnswerEvidence
from app.chat.rag.retrieval import HybridFilingRetriever, RewriteRequest
from app.chat.runtime_metrics import record_provider_call
from app.chat.schemas import (
    AnswerEvidencePack,
    ApprovedEvidenceRecord,
    EvidenceCandidate,
    StructuredContextPack,
)
from app.chat.skills.contracts import SkillExecution
from app.chat.skills.executor import DeterministicSkillExecutor
from app.chat.web.web_search import (
    BoundedWebSearchService,
    SelectedWebPage,
    WebSearchRequest,
    WebSearchResult,
)
from app.models.company_model import Company
from app.models.research_model import Filing
from app.quota.identity import RequestPrincipal

_SECTION_HEADING_HINTS: tuple[tuple[str, str], ...] = (
    (r"\brisk factor|\brisks?\b|风险", "risk factor"),
    (r"\bmd&a\b|management'?s discussion|管理层讨论", "management"),
    (r"\bbusiness\b|business model|主营|业务", "business"),
    (r"\blegal proceeding|litigation|诉讼", "legal proceeding"),
    (r"\bproperti|facilit|物业|设施", "propert"),
    (r"\bcontrols and procedures|internal control|内部控制", "controls"),
)

_CURRENT_WEB_MARKERS = (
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
_EXTERNAL_WEB_MARKERS = (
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


@dataclass(frozen=True, slots=True)
class InternalEvidence:
    company: Company
    records: list[ApprovedEvidenceRecord]
    evidence_gaps: list[str]
    coverage: str
    analysis_skills: tuple[MarketAnalysisSkill, ...] = ()


class CompanyResearchEvidencePipeline:
    def __init__(
        self,
        repository: SqlStructuredContextRepository,
        retriever: HybridFilingRetriever,
        web_search: BoundedWebSearchService,
        market_analysis: MarketAnalysisProvider | None = None,
        *,
        now: Callable[[], datetime] | None = None,
        section_read_limit: int = 4,
        skill_executor: DeterministicSkillExecutor | None = None,
    ) -> None:
        if section_read_limit <= 0:
            raise ValueError("section_read_limit must be positive")
        self._repository = repository
        self._retriever = retriever
        self._web_search = web_search
        self._market_analysis = market_analysis
        self._now = now or (lambda: datetime.now(UTC))
        self._section_read_limit = section_read_limit
        self._skill_executor = skill_executor or DeterministicSkillExecutor()

    async def prepare_internal(
        self,
        *,
        company: Company,
        structured_context: StructuredContextPack,
        question: str,
        context_labels: list[str],
        history: list[str],
        summary: str | None,
        locale: str,
        analysis_skills: list[MarketAnalysisSkill] | None = None,
        retrieval_strategy: RetrievalStrategy = "targeted_search",
    ) -> InternalEvidence:
        if company.id is None:
            raise ValueError("persisted company required")
        records = [
            ApprovedEvidenceRecord(
                company_id=company.id,
                candidate=candidate,
                source_text=candidate.excerpt,
            )
            for candidate in structured_context.evidence
        ]
        market_gaps: list[str] = []
        selected_skills = analysis_skills or []
        filings = _evidence_filings(self._repository, company.id)
        filing = filings[0] if filings else None
        market_task = None
        if selected_skills and self._market_analysis is not None:
            record_provider_call()
            market_task = asyncio.create_task(
                self._market_analysis.collect(
                    company=company, question=question, skills=selected_skills
                )
            )
        filing_task = None
        indexed_filings = [
            item for item in filings if self._repository.filing_is_indexed(item.id)
        ]
        if indexed_filings:
            record_provider_call()
            filing_task = asyncio.create_task(
                self._retrieve_filings(
                    company=company,
                    filings=indexed_filings,
                    question=question,
                    context_labels=context_labels,
                    history=history,
                    summary=summary,
                    locale=locale,
                    retrieval_strategy=retrieval_strategy,
                )
            )
        if len(indexed_filings) < len(filings):
            market_gaps.append("FILING_INCREMENTAL_INDEX_PARTIAL")
        if market_task is not None:
            try:
                async with asyncio.timeout(20):
                    market_records = await market_task
                records.extend(market_records)
                if len(market_records) < len(selected_skills):
                    market_gaps.append("MARKET_ANALYSIS_DATA_PARTIAL")
            except Exception:
                market_gaps.append("MARKET_ANALYSIS_DATA_UNAVAILABLE")
        elif selected_skills:
            market_gaps.append("MARKET_ANALYSIS_DATA_UNAVAILABLE")
        if filing_task is not None:
            try:
                filing_records, filing_gaps = await filing_task
                records.extend(filing_records)
                market_gaps.extend(filing_gaps)
            except Exception:
                logger.opt(exception=True).warning(
                    "Filing evidence retrieval unavailable for {}", company.symbol
                )
                market_gaps.append("FILING_RETRIEVAL_UNAVAILABLE")
        gaps = [
            gap.code
            for gap in structured_context.gaps
            if _gap_is_relevant(gap.resource, question)
        ]
        gaps.extend(market_gaps)
        if _filing_question(question) and filing is None:
            gaps.append("FILING_TEXT_MISSING")
        elif (
            _filing_question(question)
            and filing is not None
            and not self._repository.filing_is_indexed(filing.id)
        ):
            gaps.append("FILING_INDEX_MISSING")
        gaps = list(dict.fromkeys(gaps))
        coverage = "complete" if records and not gaps else "partial"
        if not records:
            coverage = "insufficient"
        return InternalEvidence(
            company,
            records,
            gaps,
            coverage,
            tuple(selected_skills),
        )

    async def _retrieve_filings(
        self,
        *,
        company,
        filings,
        question,
        context_labels,
        history,
        summary,
        locale,
        retrieval_strategy,
    ) -> tuple[list[ApprovedEvidenceRecord], list[str]]:
        records: list[ApprovedEvidenceRecord] = []
        gaps: list[str] = []
        if retrieval_strategy in ("targeted_search", "hybrid"):
            retrieval = await self._retriever.retrieve(
                RewriteRequest(
                    company_name=company.name,
                    symbol=company.symbol,
                    locale=locale,
                    question=question,
                    context_labels=context_labels,
                    history=history,
                    summary=summary,
                ),
                company_id=company.id,
                filing_ids=tuple(filing.id for filing in filings),
            )
            filings_by_id = {filing.id: filing for filing in filings}
            records.extend(
                _filing_record(
                    company,
                    filings_by_id[chunk.filing_id],
                    chunk,
                    question,
                    self._now(),
                )
                for chunk in retrieval.chunks
                if chunk.filing_id in filings_by_id
            )
        if retrieval_strategy in ("section_read", "hybrid"):
            remaining = self._section_read_limit
            section_count = 0
            section_filings = (
                list(reversed(filings)) if _current_question(question) else filings
            )
            for filing in section_filings:
                if remaining <= 0:
                    break
                sections = self._repository.filing_sections(
                    filing.id,
                    headings=_section_headings(question, context_labels),
                    limit=remaining,
                )
                records.extend(
                    _section_record(company, filing, section, question, self._now())
                    for section in sections
                )
                section_count += len(sections)
                remaining -= len(sections)
            if not section_count:
                gaps.append("FILING_SECTION_TEXT_MISSING")
        return records, gaps

    async def add_web(
        self,
        *,
        internal: InternalEvidence,
        company: Company,
        question: str,
        locale: str,
        principal: RequestPrincipal,
        conversation_id: UUID,
        assistant_message_id: UUID,
    ) -> PreparedAnswerEvidence:
        if internal.company.id != company.id or company.id is None:
            raise ValueError("internal evidence company mismatch")
        internal_pack = AnswerEvidencePack(
            company_id=company.id,
            company_name=company.name,
            symbol=company.symbol,
            records=list(internal.records),
            evidence_gaps=list(internal.evidence_gaps),
            web_search_used=False,
        )
        internal_executions = self._skill_executor.evaluate(
            internal.analysis_skills,
            internal_pack,
        )
        if _web_search_needed(
            internal,
            question,
            internal_executions,
            now=self._now(),
        ):
            record_provider_call()
            result = await self._web_search.search(
                WebSearchRequest(
                    question=question,
                    company_name=company.name,
                    symbol=company.symbol,
                    locale=locale,
                    internal_coverage=internal.coverage,
                    official_hosts=_official_hosts(internal.records),
                    principal_scope=_principal_scope(principal),
                    conversation_id=conversation_id,
                    message_id=assistant_message_id,
                )
            )
        else:
            result = WebSearchResult(decision="not_needed")
        records = list(internal.records)
        records.extend(_web_record(page, question) for page in result.selected_pages)
        gaps = list(internal.evidence_gaps)
        if result.evidence_gap is not None:
            gaps.append(result.evidence_gap)
        pack = AnswerEvidencePack(
            company_id=company.id,
            company_name=company.name,
            symbol=company.symbol,
            records=records,
            evidence_gaps=list(dict.fromkeys(gaps)),
            web_search_used=bool(result.selected_pages),
        )
        executions = self._skill_executor.evaluate(
            internal.analysis_skills,
            pack,
        )
        return PreparedAnswerEvidence(pack, result.traces, executions)


class DeterministicConversationSummarizer:
    def __init__(self, *, max_chars: int = 4_000) -> None:
        self._max_chars = max_chars

    async def summarize(
        self,
        *,
        previous_summary: str | None,
        messages: list[str],
        locale: str,
    ) -> str:
        del locale
        values = [value.strip() for value in [previous_summary, *messages] if value]
        summary = "\n".join(values)
        if len(summary) <= self._max_chars:
            return summary
        return summary[-self._max_chars :].lstrip()


def _filing_record(
    company,
    filing: Filing,
    chunk,
    question: str,
    retrieved_at: datetime,
):
    excerpt = _relevant_excerpt(chunk.text, question, limit=600)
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


def _web_search_needed(
    internal: InternalEvidence,
    question: str,
    skill_executions: tuple[SkillExecution, ...] = (),
    *,
    now: datetime | None = None,
) -> bool:
    if requires_recent_news(question):
        return not _has_fresh_recent_news(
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
    if any(marker in normalized for marker in _CURRENT_WEB_MARKERS):
        return True
    if any(marker in normalized for marker in _EXTERNAL_WEB_MARKERS):
        return True
    if internal.coverage == "insufficient" or not internal.records:
        return True
    return not any(
        record.candidate.source_kind in {"filing", "financial"}
        for record in internal.records
    )


def _has_fresh_recent_news(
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
            and (published := _parse_timestamp(item.get("published_at"))) is not None
        ]
        if any(published >= freshness_cutoff for published in dated_items):
            return True
        if not dated_items and record.candidate.retrieved_at >= freshness_cutoff:
            return True
    return False


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _section_record(
    company,
    filing: Filing,
    section,
    question: str,
    retrieved_at: datetime,
):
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
        excerpt=_relevant_excerpt(text, question, limit=600),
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


def _section_headings(question: str, context_labels: list[str]) -> list[str]:
    """Filing item headings the question or selected context names explicitly."""
    haystack = " ".join([question, *context_labels]).lower()
    return [
        heading
        for pattern, heading in _SECTION_HEADING_HINTS
        if re.search(pattern, haystack)
    ]


def _evidence_filings(repository, company_id: int) -> list[Filing]:
    loader = getattr(repository, "evidence_filings", None)
    if loader is not None:
        return list(loader(company_id))
    filing = repository.latest_filing(company_id)
    return [filing] if filing is not None else []


def _current_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in _CURRENT_WEB_MARKERS)


def _web_record(page: SelectedWebPage, question: str) -> ApprovedEvidenceRecord:
    excerpt = _relevant_excerpt(page.body_text, question, limit=600)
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


def _relevant_excerpt(body: str, question: str, *, limit: int) -> str:
    normalized = " ".join(body.split())
    if len(normalized) <= limit:
        return normalized

    english_terms = {
        term.casefold()
        for term in re.findall(r"[A-Za-z][A-Za-z0-9.-]{2,}", question)
        if term.casefold() not in _EXCERPT_STOPWORDS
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


_EXCERPT_STOPWORDS = {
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


def _official_hosts(records: list[ApprovedEvidenceRecord]) -> tuple[str, ...]:
    hosts: list[str] = []
    for record in records:
        if record.candidate.source_tier != "primary":
            continue
        host = urlsplit(record.candidate.source_url).hostname
        if host and not host.endswith("sec.gov"):
            hosts.append(host.casefold())
    return tuple(dict.fromkeys(hosts))


def _principal_scope(principal: RequestPrincipal) -> str:
    if principal.principal_type == "user" and principal.user_id is not None:
        return f"user-{principal.user_id}"
    return f"guest-{principal.principal_hash[:32]}"


def _filing_question(question: str) -> bool:
    return (
        re.search(
            r"\b(10-k|20-f|filing|revenue|margin|cash flow|income|balance sheet)\b|"
            r"财报|营收|利润|毛利率|现金流|资产负债",
            question,
            re.IGNORECASE,
        )
        is not None
    )


def _gap_is_relevant(resource: str, question: str) -> bool:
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
