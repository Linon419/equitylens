from typing import Literal, cast

FINANCE_SKILLS_UPSTREAM_REPOSITORY = "https://github.com/himself65/finance-skills"
FINANCE_SKILLS_UPSTREAM_VERSION = "finance-market-analysis@10.0.0"
FINANCE_SKILLS_UPSTREAM_COMMIT = "81e1f50900a1b967fa34e5777ea560429311f7f0"

MarketAnalysisSkill = Literal[
    "company-valuation",
    "earnings-preview",
    "earnings-recap",
    "estimate-analysis",
    "etf-premium",
    "options-payoff",
    "saas-valuation-compression",
    "sepa-strategy",
    "stock-correlation",
    "stock-liquidity",
    "yfinance-data",
]

MARKET_ANALYSIS_SKILLS: tuple[MarketAnalysisSkill, ...] = (
    "company-valuation",
    "earnings-preview",
    "earnings-recap",
    "estimate-analysis",
    "etf-premium",
    "options-payoff",
    "saas-valuation-compression",
    "sepa-strategy",
    "stock-correlation",
    "stock-liquidity",
    "yfinance-data",
)

_INFERENCE_TRIGGERS: tuple[tuple[MarketAnalysisSkill, tuple[str, ...]], ...] = (
    ("company-valuation", ("dcf", "fair value", "intrinsic value", "估值", "合理价")),
    ("earnings-preview", ("earnings preview", "reports next", "财报预期", "财报前")),
    ("earnings-recap", ("earnings recap", "beat earnings", "财报复盘", "业绩复盘")),
    (
        "estimate-analysis",
        ("estimate revision", "consensus estimate", "预期修正", "一致预期"),
    ),
    ("etf-premium", ("premium to nav", "discount to nav", "etf 溢价", "etf 折价")),
    (
        "options-payoff",
        ("option payoff", "call spread", "put spread", "期权收益", "盈亏图"),
    ),
    (
        "saas-valuation-compression",
        ("valuation compression", "arr multiple", "估值压缩"),
    ),
    ("sepa-strategy", ("sepa", "minervini", "vcp", "趋势模板")),
    ("stock-correlation", ("correlation", "pair trading", "相关性", "对冲标的")),
    ("stock-liquidity", ("liquidity", "bid-ask", "amihud", "流动性", "买卖价差")),
    (
        "yfinance-data",
        (
            "yfinance",
            "latest news",
            "recent news",
            "company news",
            "news",
            "dividend history",
            "options chain",
            "current share price",
            "current stock price",
            "当前股价",
            "现在股价",
            "最新新闻",
            "近期新闻",
            "最新消息",
            "最近消息",
            "新闻",
            "雅虎数据",
        ),
    ),
)

_NEWS_MARKERS = (
    "latest news",
    "recent news",
    "company news",
    "news",
    "最新新闻",
    "近期新闻",
    "最新消息",
    "最近消息",
    "新闻",
)

_PRICE_MARKERS = (
    "股价",
    "股票价格",
    "share price",
    "share-price",
    "stock price",
    "stock-price",
)
_SHORT_HORIZON_MARKERS = (
    "明天",
    "下周",
    "未来一周",
    "未来几天",
    "短期",
    "tomorrow",
    "next week",
    "coming week",
    "short term",
    "short-term",
)
_PRICE_SCENARIO_MARKERS = (
    "预估",
    "预测",
    "走势",
    "会是多少",
    "区间",
    "forecast",
    "predict",
    "outlook",
    "range",
    "where could",
)


def market_analysis_catalog() -> str:
    from app.chat.skills.registry import get_skill_registry

    return get_skill_registry().routing_catalog()


def market_analysis_playbook(
    skills: list[MarketAnalysisSkill], locale: str = "en-US"
) -> str:
    from app.chat.skills.registry import get_skill_registry

    return get_skill_registry().compile_prompt(tuple(skills), locale)


def infer_market_analysis_skills(question: str) -> list[MarketAnalysisSkill]:
    normalized = question.casefold()
    selected = [
        skill
        for skill, triggers in _INFERENCE_TRIGGERS
        if any(trigger in normalized for trigger in triggers)
    ]
    return ensure_market_analysis_skills(question, selected)


def ensure_market_analysis_skills(
    question: str,
    selected: list[str] | list[MarketAnalysisSkill],
) -> list[MarketAnalysisSkill]:
    required: list[MarketAnalysisSkill] = []
    if requires_short_horizon_price_scenario(question):
        required = ["yfinance-data", "sepa-strategy"]
    known = [skill for skill in selected if skill in MARKET_ANALYSIS_SKILLS]
    return cast(
        list[MarketAnalysisSkill],
        list(dict.fromkeys([*required, *known]))[:3],
    )


def requires_short_horizon_price_scenario(question: str) -> bool:
    normalized = question.casefold()
    price_question = any(marker in normalized for marker in _PRICE_MARKERS)
    scenario_question = any(
        marker in normalized
        for marker in (*_SHORT_HORIZON_MARKERS, *_PRICE_SCENARIO_MARKERS)
    )
    return price_question and scenario_question


def requires_recent_news(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in _NEWS_MARKERS)
