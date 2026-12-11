"""Period selection per frequency, size bounds per frequency, and the isolated stdlib-only launch."""

import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest import mock

import pytest
from conftest import POSIX_ONLY, Harness

import repo_stats
from repo_stats.metrics.common import Frequency
from repo_stats.metrics.inputs import parse_options
from repo_stats.metrics.periods import is_period
from repo_stats.metrics.render import render_svg

ACTION_PATH = Path(repo_stats.__file__).parent.parent.parent
#: The launcher the action will use.
LAUNCHER = (
    "import os, sys; sys.path.insert(0, os.path.join(os.environ['REPO_STATS_ACTION_PATH'], 'src'));"
    "assert sys.version_info >= (3, 12); from repo_stats.metrics import main; sys.exit(main())"
)


def launch(env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run the launcher in a child interpreter: ``-I -S`` hides site-packages, so a third-party import would fail."""
    return subprocess.run(
        [sys.executable, "-I", "-S", "-c", LAUNCHER],
        cwd=cwd,
        env={**env, "REPO_STATS_ACTION_PATH": str(ACTION_PATH)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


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
    (record,) = harness.state().history
    assert (record.start, record.end) == expected


@pytest.mark.parametrize(
    ("frequency", "window", "history"),
    [(Frequency.DAY, 30, 366), (Frequency.WEEK, 12, 104), (Frequency.MONTH, 12, 60)],
)
def test_unset_window_and_history_default_per_frequency(frequency: Frequency, window: int, history: int) -> None:
    options = parse_options([f"--frequency={frequency.value}"], {"GITHUB_REPOSITORY": "o/r"})
    assert (options.effective_periods(frequency), options.effective_history_limit(frequency)) == (window, history)


@pytest.mark.parametrize(
    ("argv", "window"),
    [
        pytest.param(("--frequency=day",), 30, id="day"),
        pytest.param(("--frequency=week",), 12, id="week"),
        pytest.param(("--frequency=month",), 12, id="month"),
        pytest.param(("--frequency=day", "--periods=5"), 5, id="periods-input"),
        pytest.param(("--frequency=week", "--history-limit=3"), 3, id="history-limit-below-default"),
    ],
)
@mock.patch("repo_stats.metrics.run.render_svg", autospec=True, side_effect=render_svg)
def test_run_draws_window_of_its_frequency(
    render_mock: mock.Mock, harness: Harness, argv: tuple[str, ...], window: int
) -> None:
    harness.script_ok()
    assert harness.run(*argv) == 0
    assert render_mock.call_args.args[1].periods == window


@pytest.mark.parametrize("frequency", ["day", "week", "month"])
def test_defaults_per_frequency_produce_a_small_valid_file(harness: Harness, frequency: str) -> None:
    harness.script_ok()
    assert harness.run(f"--frequency={frequency}") == 0
    assert harness.svg.stat().st_size < 1_000_000


@POSIX_ONLY
def test_actual_launch_is_isolated_and_stdlib_only(harness: Harness, tmp_path: Path) -> None:
    harness.script_ok()
    shadow = tmp_path / "shadow"
    (shadow / "repo_stats").mkdir(parents=True)
    (shadow / "repo_stats" / "__init__.py").write_text("raise SystemExit('shadow package imported')", encoding="utf-8")
    (shadow / "random.py").write_text("raise SystemExit('shadow stdlib module imported')", encoding="utf-8")
    env = harness.env(PYTHONPATH=str(shadow), TZ="UTC", REPO_STATS_OUTPUT="launched.svg")
    done = launch({**env, "PATH": os.environ.get("PATH", "")}, cwd=shadow)
    assert done.returncode == 0, done.stderr
    assert (harness.workspace / "launched.svg").is_file()
    assert not (shadow / "launched.svg").exists()


@POSIX_ONLY
def test_launch_exits_nonzero_on_failure(harness: Harness, tmp_path: Path) -> None:
    done = launch(harness.env(REPO_STATS_OUTPUT="../x.svg"), cwd=tmp_path)
    assert done.returncode == 1
    assert "error: output must name a file (no trailing slash) and have no .. segment" in done.stderr


def test_short_week_at_calendar_end_is_not_a_period() -> None:
    assert not is_period(date(9999, 12, 27), date(9999, 12, 31), Frequency.WEEK)
