import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import yfinance as yf
from loguru import logger

from app.chat.market.market_analysis_skills import (
    FINANCE_SKILLS_UPSTREAM_COMMIT,
    FINANCE_SKILLS_UPSTREAM_REPOSITORY,
    FINANCE_SKILLS_UPSTREAM_VERSION,
    MarketAnalysisSkill,
)
from app.chat.market.yahoo_market_data import json_safe, mapping, read
from app.chat.market.yahoo_market_payloads import build_skill_payload
from app.chat.schemas import ApprovedEvidenceRecord, EvidenceCandidate
from app.models.company_model import Company

MetricPath = tuple[str | int, ...]
_YAHOO_CACHE_TTL_SECONDS = 15 * 60
_YAHOO_CACHE_MAX_ENTRIES = 256
_YahooCacheKey = tuple[int, str, str, tuple[str, ...]]
_YahooCacheValue = tuple[float, list[ApprovedEvidenceRecord]]

_COMMON_EXCERPT_FIELDS: tuple[tuple[str, MetricPath], ...] = (
    ("Current price", ("quote", "currentPrice")),
    ("Currency", ("quote", "currency")),
    ("Market cap", ("quote", "marketCap")),
)
_EXCERPT_FIELDS: dict[
    MarketAnalysisSkill,
    tuple[tuple[str, MetricPath], ...],
] = {
    "company-valuation": (
        ("Current price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("Market cap", ("quote", "marketCap")),
        ("Enterprise value", ("quote", "enterpriseValue")),
        ("Trailing P/E", ("quote", "trailingPE")),
        ("Forward P/E", ("quote", "forwardPE")),
        ("Price/book", ("quote", "priceToBook")),
        ("Free cash flow", ("quote", "freeCashflow")),
    ),
    "etf-premium": (
        ("Market price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("NAV", ("quote", "navPrice")),
        ("Premium/discount (%)", ("premium_discount_percent",)),
        ("Bid-ask spread (%)", ("spread_percent",)),
    ),
    "sepa-strategy": (
        ("Current price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("SMA 50", ("moving_averages", "sma_50")),
        ("SMA 150", ("moving_averages", "sma_150")),
        ("SMA 200", ("moving_averages", "sma_200")),
        ("52-week high", ("52_week", "high")),
        ("52-week low", ("52_week", "low")),
        ("12-month return", ("returns", "stock_12m")),
    ),
    "stock-correlation": (
        ("Primary symbol", ("primary_symbol",)),
        ("Comparison", ("pairs", 0, "comparison_symbol")),
        ("Lookback", ("lookback",)),
        ("Pearson correlation", ("pairs", 0, "pearson_correlation")),
        ("R-squared", ("pairs", 0, "r_squared")),
        ("Beta", ("pairs", 0, "beta_to_comparison")),
        ("Observations", ("pairs", 0, "observations")),
    ),
    "stock-liquidity": (
        ("Current price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("Bid-ask spread (%)", ("spread_percent",)),
        ("Average daily volume (20d)", ("average_daily_volume_20d",)),
        (
            "Average daily dollar volume (20d)",
            ("average_daily_dollar_volume_20d",),
        ),
        ("Relative volume (20d)", ("latest_relative_volume_to_20d",)),
        ("Daily turnover (%)", ("daily_turnover_percent",)),
    ),
    "yfinance-data": (
        ("Current price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("Market cap", ("quote", "marketCap")),
        ("Trailing P/E", ("quote", "trailingPE")),
        ("Forward P/E", ("quote", "forwardPE")),
        ("Revenue", ("quote", "totalRevenue")),
        ("Free cash flow", ("quote", "freeCashflow")),
        ("Total debt", ("quote", "totalDebt")),
        ("Latest headline", ("recent_news", 0, "title")),
        ("Headline published", ("recent_news", 0, "published_at")),
    ),
    "earnings-recap": (
        ("Current price", ("quote", "currentPrice")),
        ("Currency", ("quote", "currency")),
        ("Latest headline", ("recent_news", 0, "title")),
        ("Headline published", ("recent_news", 0, "published_at")),
    ),
}


class YahooMarketAnalysisProvider:
    def __init__(
        self,
        ticker_factory: Callable[[str], Any] = yf.Ticker,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._ticker_factory = ticker_factory
        self._now = now or (lambda: datetime.now(UTC))
        self._cache: dict[_YahooCacheKey, _YahooCacheValue] = {}

    async def collect(
        self,
        *,
        company: Company,
        question: str,
        skills: list[MarketAnalysisSkill],
    ) -> list[ApprovedEvidenceRecord]:
        if company.id is None:
            raise ValueError("persisted company required")
        key = (
            company.id,
            company.symbol,
            question.strip().casefold(),
            tuple(sorted(set(skills))),
        )
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < _YAHOO_CACHE_TTL_SECONDS:
            return list(cached[1])
        records = await asyncio.to_thread(
            self._collect,
            company,
            question,
            list(dict.fromkeys(skills)),
        )
        self._cache[key] = (now, records)
        if len(self._cache) > _YAHOO_CACHE_MAX_ENTRIES:
            oldest = min(self._cache, key=lambda item: self._cache[item][0])
            self._cache.pop(oldest, None)
        return records

    def _collect(
        self,
        company: Company,
        question: str,
        skills: list[MarketAnalysisSkill],
    ) -> list[ApprovedEvidenceRecord]:
        ticker = self._ticker_factory(company.symbol)
        info = mapping(read(ticker, "info", {}))
        fast_info = mapping(read(ticker, "fast_info", {}))
        observed_at = self._now()
        records = []
        for skill in skills:
            try:
                payload = build_skill_payload(
                    skill,
                    ticker=ticker,
                    ticker_factory=self._ticker_factory,
                    info=info,
                    fast_info=fast_info,
                    question=question,
                    symbol=company.symbol,
                )
            except Exception:
                logger.warning(
                    "Yahoo market-analysis collection failed for {} and {}",
                    company.symbol,
                    skill,
                )
                continue
            records.append(
                _evidence_record(
                    company=company,
                    skill=skill,
                    payload=payload,
                    observed_at=observed_at,
                )
            )
        return records


def _evidence_record(
    *,
    company: Company,
    skill: MarketAnalysisSkill,
    payload: dict[str, Any],
    observed_at: datetime,
) -> ApprovedEvidenceRecord:
    serialized = json.dumps(
        {
            "provider": "Yahoo Finance via yfinance",
            "skill": skill,
            "symbol": company.symbol,
            "retrieved_at": observed_at.isoformat(),
            "data": json_safe(payload),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    candidate = EvidenceCandidate(
        evidence_id=f"financial:yahoo:{skill}:{company.symbol}",
        source_kind="financial",
        source_id=f"{skill}:{company.symbol}",
        title=f"{company.symbol} Yahoo market analysis · {skill}",
        source_url=f"https://finance.yahoo.com/quote/{quote(company.symbol, safe='')}",
        source_anchor=skill,
        excerpt=_citation_excerpt(
            symbol=company.symbol,
            skill=skill,
            payload=payload,
            observed_at=observed_at,
        ),
        published_at=None,
        retrieved_at=observed_at,
        source_tier="trusted_secondary",
        verification="supporting",
        attributes={
            "provider": "yfinance",
            "analysis_skill": skill,
            "upstream_repository": FINANCE_SKILLS_UPSTREAM_REPOSITORY,
            "upstream_version": FINANCE_SKILLS_UPSTREAM_VERSION,
            "upstream_commit": FINANCE_SKILLS_UPSTREAM_COMMIT,
        },
    )
    return ApprovedEvidenceRecord(
        company_id=company.id,
        candidate=candidate,
        source_text=serialized,
    )


def _citation_excerpt(
    *,
    symbol: str,
    skill: MarketAnalysisSkill,
    payload: dict[str, Any],
    observed_at: datetime,
) -> str:
    fields = _EXCERPT_FIELDS.get(skill, _COMMON_EXCERPT_FIELDS)
    metrics = [
        f"{label}: {_format_metric(value)}"
        for label, path in fields
        if (value := _path_value(payload, path)) is not None
    ]
    heading = skill.replace("-", " ")
    prefix = (
        f"{symbol} {heading} snapshot from Yahoo Finance, "
        f"retrieved {observed_at.date().isoformat()}."
    )
    if not metrics:
        return f"{prefix} Structured fields retained for analysis."
    return f"{prefix} {'; '.join(metrics)}."


def _path_value(payload: Any, path: MetricPath) -> Any | None:
    value = payload
    for key in path:
        if isinstance(key, int):
            if not isinstance(value, list) or key >= len(value):
                return None
            value = value[key]
        elif isinstance(value, dict) and key in value:
            value = value[key]
        else:
            return None
    return value


def _format_metric(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        magnitude = abs(float(value))
        for threshold, suffix in ((1_000_000_000, "B"), (1_000_000, "M")):
            if magnitude >= threshold:
                return f"{float(value) / threshold:.2f}{suffix}"
        return f"{float(value):.4f}".rstrip("0").rstrip(".")
    if isinstance(value, list):
        return ", ".join(str(item) for item in value[:3])
    return str(value)
