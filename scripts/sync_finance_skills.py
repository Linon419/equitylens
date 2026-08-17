#!/usr/bin/env python3
"""Check or update the pinned finance-skills market-analysis snapshot."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VENDOR_ROOT = PROJECT_ROOT / "vendor" / "finance-skills"
MANIFEST_PATH = VENDOR_ROOT / "manifest.json"


def _run(*command: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        command,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _remote_head(repository: str) -> str:
    output = _run("git", "ls-remote", repository, "refs/heads/main")
    if not output:
        raise RuntimeError("upstream main branch was not found")
    return output.split(maxsplit=1)[0]


def _clone(repository: str, destination: Path) -> str:
    _run(
        "git",
        "clone",
        "--quiet",
        "--depth",
        "1",
        "--branch",
        "main",
        repository,
        str(destination),
    )
    return _run("git", "rev-parse", "HEAD", cwd=destination)


def _copy_snapshot(source: Path, manifest: dict[str, Any]) -> str:
    plugin_root = source / "plugins" / "market-analysis"
    plugin = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    selected = manifest["selected_skills"]
    target_skills = VENDOR_ROOT / "plugins" / "market-analysis" / "skills"
    target_skills.mkdir(parents=True, exist_ok=True)

    for skill in selected:
        source_skill = plugin_root / "skills" / skill
        if not (source_skill / "SKILL.md").is_file():
            raise RuntimeError(f"upstream skill is missing: {skill}")
        target_skill = target_skills / skill
        if target_skill.exists():
            shutil.rmtree(target_skill)
        shutil.copytree(source_skill, target_skill)

    target_plugin = target_skills.parent / "plugin.json"
    shutil.copy2(plugin_root / "plugin.json", target_plugin)
    shutil.copy2(source / "LICENSE", VENDOR_ROOT / "LICENSE")
    return str(plugin["version"])


def check() -> int:
    manifest = _manifest()
    head = _remote_head(manifest["repository"])
    pinned = manifest["upstream_commit"]
    status = "current" if head == pinned else "update available"
    print(f"{status}: pinned={pinned} upstream={head}")
    return 0 if head == pinned else 1


def update() -> int:
    manifest = _manifest()
    with tempfile.TemporaryDirectory(prefix="finance-skills-sync-") as temp:
        source = Path(temp) / "source"
        commit = _clone(manifest["repository"], source)
        version = _copy_snapshot(source, manifest)

    manifest["upstream_commit"] = commit
    manifest["upstream_version"] = version
    MANIFEST_PATH.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"updated finance-market-analysis to {version} at {commit}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--update", action="store_true")
    args = parser.parse_args()
    return check() if args.check else update()


if __name__ == "__main__":
    raise SystemExit(main())
