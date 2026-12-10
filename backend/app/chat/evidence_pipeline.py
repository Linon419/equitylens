import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from loguru import logger

from app.chat._evidence_records import (
    current_question as _current_question,
)
from app.chat._evidence_records import (
    evidence_filings as _evidence_filings,
)
from app.chat._evidence_records import (
    filing_question as _filing_question,
)
from app.chat._evidence_records import (
    filing_record as _filing_record,
)
from app.chat._evidence_records import (
    gap_is_relevant as _gap_is_relevant,
)
from app.chat._evidence_records import (
    official_hosts as _official_hosts,
)
from app.chat._evidence_records import (
    principal_scope as _principal_scope,
)
from app.chat._evidence_records import (
    section_headings as _section_headings,
)
from app.chat._evidence_records import (
    section_record as _section_record,
)
from app.chat._evidence_records import (
    web_record as _web_record,
)
from app.chat._evidence_records import (
    web_search_needed as _web_search_needed,
)
from app.chat.agent.intents import RetrievalStrategy
from app.chat.context.structured_repository import SqlStructuredContextRepository
from app.chat.contracts import MarketAnalysisProvider
from app.chat.market.market_analysis_skills import MarketAnalysisSkill
from app.chat.orchestrator import PreparedAnswerEvidence
from app.chat.rag.retrieval import HybridFilingRetriever, RewriteRequest
from app.chat.runtime_metrics import record_provider_call
from app.chat.schemas import (
    AnswerEvidencePack,
    ApprovedEvidenceRecord,
    StructuredContextPack,
)
from app.chat.skills.executor import DeterministicSkillExecutor
from app.chat.web.web_search import (
    BoundedWebSearchService,
    WebSearchRequest,
    WebSearchResult,
)
from app.models.company_model import Company
from app.quota.identity import RequestPrincipal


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
