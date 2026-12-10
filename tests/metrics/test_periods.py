"""Period selection per frequency, size bounds per frequency, and the isolated stdlib-only launch."""

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from conftest import POSIX_ONLY, Harness

import repo_stats
from repo_stats.metrics.state import parse_state


@pytest.mark.parametrize(
    ("frequency", "today", "expected"),
    [
        ("week", "2026-11-16", (date(2026, 11, 9), date(2026, 11, 15))),  # a Monday: the week that just ended
        ("week", "2026-11-15", (date(2026, 11, 2), date(2026, 11, 8))),  # a Sunday: that week is not complete yet
        ("week", "2026-11-18", (date(2026, 11, 9), date(2026, 11, 15))),
        ("month", "2026-11-01", (date(2026, 10, 1), date(2026, 10, 31))),
        ("month", "2026-10-31", (date(2026, 9, 1), date(2026, 9, 30))),
        ("month", "2027-01-15", (date(2026, 12, 1), date(2026, 12, 31))),
        ("month", "2026-03-01", (date(2026, 2, 1), date(2026, 2, 28))),
        ("day", "2026-11-18", (date(2026, 11, 17), date(2026, 11, 17))),
        ("day", "2026-11-17", (date(2026, 11, 16), date(2026, 11, 16))),
        ("day", "2026-01-01", (date(2025, 12, 31), date(2025, 12, 31))),
    ],
)
def test_recorded_period_is_the_latest_completed_one(
    harness: Harness, frequency: str, today: str, expected: tuple[date, date]
) -> None:
    harness.script_ok()
    assert harness.run(f"--frequency={frequency}", today=today) == 0
    (record,) = parse_state(harness.svg.read_text(encoding="utf-8")).history
    assert (record.start, record.end) == expected


@pytest.mark.parametrize("frequency", ["day", "week", "month"])
def test_defaults_per_frequency_produce_a_small_valid_file(harness: Harness, frequency: str) -> None:
    harness.script_ok()
    assert harness.run(f"--frequency={frequency}") == 0
    assert harness.svg.stat().st_size < 1_000_000


@POSIX_ONLY
def test_actual_launch_is_isolated_and_stdlib_only(harness: Harness, tmp_path: Path) -> None:
    """Run the launcher the action will use: ``-I -S`` hides site-packages, so any third-party import would fail."""
    harness.script_ok()
    src = Path(repo_stats.__file__).parent.parent
    launcher = (
        "import os, sys; sys.path.insert(0, os.path.join(os.environ['REPO_STATS_ACTION_PATH'], 'src'));"
        "assert sys.version_info >= (3, 12); from repo_stats.metrics import main; sys.exit(main())"
    )
    shadow = tmp_path / "shadow"
    (shadow / "repo_stats").mkdir(parents=True)
    (shadow / "repo_stats" / "__init__.py").write_text("raise SystemExit('shadow package imported')", encoding="utf-8")
    (shadow / "random.py").write_text("raise SystemExit('shadow stdlib module imported')", encoding="utf-8")
    env = {**harness.env(), "REPO_STATS_ACTION_PATH": str(src.parent), "PYTHONPATH": str(shadow), "TZ": "UTC"}
    env["REPO_STATS_OUTPUT"] = "launched.svg"
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", launcher],
        cwd=shadow,
        env={k: v for k, v in env.items() if k != "PATH"} | {"PATH": os.environ.get("PATH", "")},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert (harness.workspace / "launched.svg").is_file()
    assert not (shadow / "launched.svg").exists()


@POSIX_ONLY
def test_launch_exits_nonzero_on_failure(harness: Harness, tmp_path: Path) -> None:
    src = Path(repo_stats.__file__).parent.parent
    launcher = (
        "import os, sys; sys.path.insert(0, os.path.join(os.environ['REPO_STATS_ACTION_PATH'], 'src'));"
        "from repo_stats.metrics import main; sys.exit(main())"
    )
    env = {**harness.env(), "REPO_STATS_ACTION_PATH": str(src.parent), "REPO_STATS_OUTPUT": "../x.svg"}
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", launcher],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert "error:" in done.stderr
