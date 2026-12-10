from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = spec_from_file_location("release_script", ROOT / "scripts" / "release.py")
assert SPEC is not None and SPEC.loader is not None
release = module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def test_compute_next_tag_date_strategy_increments_same_day_sequence() -> None:
    assert release.compute_next_tag([], bump="date", today="2026.07.15") == (
        "v2026.07.15.1"
    )
    assert (
        release.compute_next_tag(
            ["v2026.07.14.3", "v2026.07.15.1", "v2026.07.15.2", "v0.1.0"],
            bump="date",
            today="2026.07.15",
        )
        == "v2026.07.15.3"
    )


@pytest.mark.parametrize(
    ("existing", "bump", "expected"),
    [
        ([], "patch", "v0.1.1"),
        (["v0.1.0", "v0.2.3"], "patch", "v0.2.4"),
        (["v0.1.0", "v0.2.3"], "minor", "v0.3.0"),
        (["v0.1.0", "v0.2.3"], "major", "v1.0.0"),
    ],
)
def test_compute_next_tag_semver_strategies(
    existing: list[str],
    bump: str,
    expected: str,
) -> None:
    assert release.compute_next_tag(existing, bump=bump) == expected
