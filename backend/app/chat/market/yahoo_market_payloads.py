import math
from collections.abc import Callable, Mapping
from typing import Any

from app.chat.market.market_analysis_skills import (
    MarketAnalysisSkill,
    requires_recent_news,
)
from app.chat.market.yahoo_market_data import (
    BALANCE_ROWS,
    CASH_FLOW_ROWS,
    INCOME_ROWS,
    close_returns,
    column,
    history,
    history_rows,
    json_safe,
    quote_payload,
    read,
    recent_news,
    statement,
    table,
)
from app.chat.market.yahoo_market_metrics import (
    correlation_payload,
    etf_payload,
    liquidity_payload,
    options_payload,
    sepa_payload,
)


def build_skill_payload(
    skill: MarketAnalysisSkill,
    *,
    ticker: Any,
    ticker_factory: Callable[[str], Any],
    info: Mapping[str, Any],
    fast_info: Mapping[str, Any],
    question: str,
    symbol: str,
) -> dict[str, Any]:
    quote = quote_payload(info, fast_info)
    if skill == "company-valuation":
        return _valuation_payload(ticker, quote)
    if skill == "earnings-preview":
        return _earnings_preview_payload(ticker, quote)
    if skill == "earnings-recap":
        return _earnings_recap_payload(ticker, quote)
    if skill == "estimate-analysis":
        return _estimate_payload(ticker, quote)
    if skill == "etf-premium":
        return etf_payload(quote)
    if skill == "options-payoff":
        return options_payload(ticker, quote)
    if skill == "saas-valuation-compression":
        return _saas_payload(quote)
    if skill == "sepa-strategy":
        return sepa_payload(
            ticker,
            benchmark=ticker_factory("SPY"),
            quote=quote,
        )
    if skill == "stock-correlation":
        return correlation_payload(
            ticker_factory=ticker_factory,
            primary_ticker=ticker,
            primary_symbol=symbol,
            question=question,
            info=info,
        )
    if skill == "stock-liquidity":
        return liquidity_payload(ticker, quote)
    return _general_yahoo_payload(
        ticker,
        quote,
        include_news=requires_recent_news(question),
    )


def _valuation_payload(ticker: Any, quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote": quote,
        "annual_income": statement(read(ticker, "income_stmt"), INCOME_ROWS),
        "annual_cash_flow": statement(read(ticker, "cashflow"), CASH_FLOW_ROWS),
        "annual_balance_sheet": statement(read(ticker, "balance_sheet"), BALANCE_ROWS),
        "earnings_estimates": table(read(ticker, "earnings_estimate")),
        "revenue_estimates": table(read(ticker, "revenue_estimate")),
        "growth_estimates": table(read(ticker, "growth_estimates")),
        "default_assumptions": {
            "projection_years": 5,
            "terminal_growth": 0.025,
            "equity_risk_premium": 0.055,
            "scenario_growth_shift": 0.03,
            "scenario_margin_shift": 0.02,
            "wacc_sensitivity_shift": 0.01,
        },
    }


def _earnings_preview_payload(ticker: Any, quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote": quote,
        "calendar": json_safe(read(ticker, "calendar", {})),
        "earnings_estimates": table(read(ticker, "earnings_estimate")),
        "revenue_estimates": table(read(ticker, "revenue_estimate")),
        "earnings_history": table(read(ticker, "earnings_history")),
        "eps_trend": table(read(ticker, "eps_trend")),
        "recommendations": table(read(ticker, "recommendations_summary")),
        "analyst_price_targets": json_safe(read(ticker, "analyst_price_targets", {})),
    }


def _earnings_recap_payload(ticker: Any, quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote": quote,
        "earnings_dates": table(read(ticker, "earnings_dates")),
        "quarterly_income": statement(
            read(ticker, "quarterly_income_stmt"), INCOME_ROWS
        ),
        "quarterly_cash_flow": statement(
            read(ticker, "quarterly_cashflow"), CASH_FLOW_ROWS
        ),
        "recent_price_history": history_rows(history(ticker, period="3mo"), limit=70),
        "recent_news": recent_news(read(ticker, "news", [])),
    }


def _estimate_payload(ticker: Any, quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote": quote,
        "earnings_estimates": table(read(ticker, "earnings_estimate")),
        "revenue_estimates": table(read(ticker, "revenue_estimate")),
        "eps_trend": table(read(ticker, "eps_trend")),
        "eps_revisions": table(read(ticker, "eps_revisions")),
        "growth_estimates": table(read(ticker, "growth_estimates")),
        "earnings_history": table(read(ticker, "earnings_history")),
    }


def _saas_payload(quote: dict[str, Any]) -> dict[str, Any]:
    return {
        "quote": quote,
        "web_evidence_required": [
            "dated funding-round valuations",
            "ARR at each comparable date",
            "lead investors and primary announcements",
            "public SaaS peer multiples",
        ],
    }


def _general_yahoo_payload(
    ticker: Any,
    quote: dict[str, Any],
    *,
    include_news: bool,
) -> dict[str, Any]:
    recent_history = history(ticker, period="3mo")
    payload = {
        "quote": quote,
        "recent_price_history": history_rows(recent_history, limit=70),
        "short_horizon_scenario": _short_horizon_scenario(recent_history, quote),
        "annual_income": statement(read(ticker, "income_stmt"), INCOME_ROWS),
        "annual_cash_flow": statement(read(ticker, "cashflow"), CASH_FLOW_ROWS),
        "annual_balance_sheet": statement(read(ticker, "balance_sheet"), BALANCE_ROWS),
        "actions": table(read(ticker, "actions"), limit=12),
    }
    if include_news:
        payload["recent_news"] = recent_news(read(ticker, "news", []))
    return payload


def _short_horizon_scenario(frame: Any, quote: dict[str, Any]) -> dict[str, Any]:
    returns = close_returns(frame)
    closes = column(frame, "Close")
    if returns is None or len(returns) < 10 or closes is None or closes.empty:
        return {}
    observations = returns.tail(20)
    daily_volatility = float(observations.std())
    if not math.isfinite(daily_volatility) or daily_volatility <= 0:
        return {}
    current_price = float(quote.get("currentPrice") or closes.iloc[-1])
    daily_drift = float(observations.mean())
    daily_drift = max(-daily_volatility, min(daily_volatility, daily_drift))
    horizon_sessions = 5
    weekly_sigma = daily_volatility * math.sqrt(horizon_sessions)
    base_midpoint = current_price * (1 + daily_drift * horizon_sessions)
    sigma_amount = current_price * weekly_sigma

    def price(value: float) -> float:
        return round(max(0.01, value), 2)

    return {
        "horizon_sessions": horizon_sessions,
        "lookback_sessions": len(observations),
        "method": "20-session mean daily return and realized volatility",
        "current_price": price(current_price),
        "daily_mean_return_percent": round(daily_drift * 100, 4),
        "daily_realized_volatility_percent": round(daily_volatility * 100, 4),
        "five_session_sigma_percent": round(weekly_sigma * 100, 4),
        "bull_range": [
            price(base_midpoint + 0.25 * sigma_amount),
            price(base_midpoint + sigma_amount),
        ],
        "base_range": [
            price(base_midpoint - 0.25 * sigma_amount),
            price(base_midpoint + 0.25 * sigma_amount),
        ],
        "bear_range": [
            price(base_midpoint - sigma_amount),
            price(base_midpoint - 0.25 * sigma_amount),
        ],
        "confidence": "low",
    }
