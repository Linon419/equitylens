import json
from pathlib import Path

from app.chat.market_analysis_skills import (
    FINANCE_SKILLS_UPSTREAM_COMMIT,
    FINANCE_SKILLS_UPSTREAM_REPOSITORY,
    FINANCE_SKILLS_UPSTREAM_VERSION,
    MARKET_ANALYSIS_SKILLS,
    market_analysis_playbook,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
VENDOR_ROOT = PROJECT_ROOT / "vendor" / "finance-skills"


def test_market_analysis_catalog_contains_all_upstream_skills() -> None:
    assert set(MARKET_ANALYSIS_SKILLS) == {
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
    }


def test_playbook_contains_only_selected_market_analysis_skills() -> None:
    prompt = market_analysis_playbook(["company-valuation", "stock-liquidity"])

    assert "company-valuation" in prompt
    assert "stock-liquidity" in prompt
    assert "earnings-preview" not in prompt
    assert "DCF" in prompt
    assert "Amihud" in prompt
    assert "research and educational" in prompt


def test_upstream_manifest_matches_runtime_provenance() -> None:
    manifest = json.loads((VENDOR_ROOT / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["repository"] == FINANCE_SKILLS_UPSTREAM_REPOSITORY
    assert manifest["upstream_commit"] == FINANCE_SKILLS_UPSTREAM_COMMIT
    assert (
        f"finance-market-analysis@{manifest['upstream_version']}"
        == FINANCE_SKILLS_UPSTREAM_VERSION
    )
    assert set(manifest["selected_skills"]) == set(MARKET_ANALYSIS_SKILLS)


def test_vendored_snapshot_contains_every_selected_skill() -> None:
    skills_root = VENDOR_ROOT / "plugins" / "market-analysis" / "skills"

    assert all(
        (skills_root / skill / "SKILL.md").is_file() for skill in MARKET_ANALYSIS_SKILLS
    )


def test_etf_playbook_includes_upstream_v10_safety_rules() -> None:
    prompt = market_analysis_playbook(["etf-premium"])

    assert "holding returns" in prompt
    assert "dealer-positioning sign convention" in prompt
    assert "upper-bound heuristics" in prompt


def test_yfinance_playbook_requires_short_horizon_scenarios() -> None:
    prompt = market_analysis_playbook(["yfinance-data"])

    assert "Bull/Base/Bear ranges" in prompt
    assert "realized volatility" in prompt
