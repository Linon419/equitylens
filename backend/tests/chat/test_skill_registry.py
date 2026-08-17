import shutil
from pathlib import Path
from time import perf_counter_ns

import pytest
import yaml

from app.chat.skills.contracts import SkillExecution, SkillSelection
from app.chat.skills.registry import (
    SkillRegistry,
    _resolve_vendor_manifest,
    get_skill_registry,
)


def test_all_vendored_skills_validate_at_startup() -> None:
    registry = get_skill_registry()

    assert len(registry.ids) == 11
    assert registry.get("company-valuation").required_providers == (
        "filing",
        "yahoo",
        "web",
    )


def test_container_layout_resolves_packaged_vendor_manifest(tmp_path: Path) -> None:
    application_root = tmp_path / "app"
    manifest = application_root / "vendor/finance-skills/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")

    assert _resolve_vendor_manifest(application_root) == manifest


def test_application_factory_preloads_skill_registry(monkeypatch) -> None:
    import app.main as app_main

    calls = 0

    def preload() -> object:
        nonlocal calls
        calls += 1
        return object()

    monkeypatch.setattr(app_main, "get_skill_registry", preload)

    app_main.create_app()

    assert calls == 1


def test_compiled_prompt_contains_only_selected_skills_and_is_bounded() -> None:
    registry = get_skill_registry()

    prompt = registry.compile_prompt(
        ("company-valuation", "stock-liquidity"), "en-US"
    )

    assert "## Skill: company-valuation" in prompt
    assert "## Skill: stock-liquidity" in prompt
    assert "## Skill: earnings-preview" not in prompt
    assert len(prompt.encode()) <= 16_384
    assert prompt.startswith("<market_analysis_playbooks>")
    assert prompt.endswith("</market_analysis_playbooks>")
    assert prompt.count("## Skill:") == 2


def test_warm_registry_lookup_p95_is_below_one_millisecond() -> None:
    registry = get_skill_registry()
    durations = []
    for _ in range(2_000):
        started = perf_counter_ns()
        registry.get("yfinance-data")
        durations.append((perf_counter_ns() - started) / 1_000_000)
    durations.sort()

    assert durations[int(len(durations) * 0.95)] < 1.0


def test_manifest_rejects_unknown_skill_wiring(tmp_path: Path) -> None:
    repository_root = Path(__file__).resolve().parents[3]
    vendor_root = tmp_path / "vendor"
    shutil.copytree(repository_root / "vendor/finance-skills", vendor_root)
    wiring = yaml.safe_load(
        (repository_root / "backend/app/chat/skills/manifest.yaml").read_text()
    )
    wiring["skills"]["unknown-skill"] = wiring["skills"]["yfinance-data"]
    wiring_path = tmp_path / "manifest.yaml"
    wiring_path.write_text(yaml.safe_dump(wiring), encoding="utf-8")

    with pytest.raises(ValueError, match="skill wiring mismatch"):
        SkillRegistry(
            vendor_manifest=vendor_root / "manifest.json",
            wiring_manifest=wiring_path,
        )


def test_manifest_rejects_source_group_outside_vendor_root(tmp_path: Path) -> None:
    repository_root = Path(__file__).resolve().parents[3]
    vendor_root = tmp_path / "vendor"
    shutil.copytree(repository_root / "vendor/finance-skills", vendor_root)
    manifest = yaml.safe_load((vendor_root / "manifest.json").read_text())
    manifest["source_group"] = "../outside"
    (vendor_root / "manifest.json").write_text(
        yaml.safe_dump(manifest),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="escapes vendor root"):
        SkillRegistry(
            vendor_manifest=vendor_root / "manifest.json",
            wiring_manifest=(
                repository_root / "backend/app/chat/skills/manifest.yaml"
            ),
        )


def test_typed_skill_contracts_reject_inconsistent_values() -> None:
    selection = SkillSelection(
        selected_ids=["yfinance-data"],
        confidence=0.9,
        resolved_question="What is the current price?",
    )
    assert selection.selected_ids == ["yfinance-data"]

    with pytest.raises(ValueError, match="missing inputs"):
        SkillExecution(
            skill_id="yfinance-data",
            available_inputs=("quote",),
            missing_inputs=("currency",),
            duration_ms=1,
            status="completed",
        )
