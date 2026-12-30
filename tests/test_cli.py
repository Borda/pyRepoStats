import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import matplotlib.pyplot as plt
import pandas as pd
import pytest

from repo_stats.__main__ import cli_main, commands
from repo_stats.cli import analyze
from repo_stats.data_io import convert_date
from repo_stats.hosts.dependents import DependentsList
from repo_stats.visual import draw_comments_timeline


@pytest.fixture
def temp_output_with_cache(tmp_path):
    """Create a temporary output directory with cached test data."""
    shutil.copy(Path(__file__).parent / "fixtures" / "dump-github_Borda-pyRepoStats.json", tmp_path)
    return str(tmp_path)


def run_cli(args: str) -> None:
    """Run the CLI entry point with a command line."""
    with mock.patch("argparse._sys.argv", ["any.py", *args.split()]):
        cli_main()


def test_missing_cache_explains_how_to_fetch(tmp_path):
    """Offline analysis exits cleanly with both ways to fetch missing data."""
    result = subprocess.run(
        [sys.executable, "-m", "repo_stats", "analyze", "o/r", "--output_path", str(tmp_path)],
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode != 0
    assert "Traceback" not in result.stderr
    assert "scrape" in result.stderr
    assert "--offline false" in result.stderr


def test_importing_cli_keeps_caller_display_setting():
    """The display override belongs to the analyze command, not to importing the module."""
    code = (
        "import pandas as pd; pd.set_option('display.max_columns', 7); import repo_stats.cli; "
        "print(pd.get_option('display.max_columns'))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120)
    assert done.stdout.strip() == "7"


@pytest.mark.parametrize(
    ("cli_args", "description"),
    [
        ("--help", "Scrape repository data from GitHub."),
        ("--help", "Analyze repository data."),
        ("analyze --help", "Define beginning time period."),
        ("dependents --help", "Number of pages to read at most for each type, source and package"),
    ],
)
def test_help_describes_commands_and_options(cli_args, description, capsys):
    """The help shows the docstring texts, with only the declared dependencies installed."""
    with pytest.raises(SystemExit, match="^0$"):
        run_cli(cli_args)
    # the parser wraps the text by the terminal width
    assert description in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("command", ["scrape", "analyze"])
def test_print_config_masks_auth_token(command, capsys):
    """Keep the supplied token out of both output streams when printing configuration."""
    with pytest.raises(SystemExit, match="^0$"):
        run_cli(f"{command} o/r --auth_token sample-sentinel --print_config")
    output = capsys.readouterr()
    assert "sample-sentinel" not in output.out + output.err
    assert "auth_token:" in output.out
    assert "**********" in output.out


@pytest.mark.parametrize("command", ["scrape", "analyze"])
@mock.patch("repo_stats.cli.GitHub", autospec=True, side_effect=RuntimeError("stop at GitHub"))
def test_cli_passes_plain_token_to_github(github, command):
    """CLI parsing preserves the original token for GitHub authentication."""
    with pytest.raises(RuntimeError, match="stop at GitHub"):
        run_cli(f"{command} o/r --auth_token sample-sentinel")
    token = github.call_args.kwargs["auth_token"]
    assert isinstance(token, str)
    assert token == "sample-sentinel"


@pytest.mark.parametrize("command", ["scrape", "analyze"])
@mock.patch("repo_stats.cli.GitHub", autospec=True, side_effect=RuntimeError("stop at GitHub"))
def test_python_passes_plain_token_to_github(github, command):
    """Python callers can continue passing ordinary strings directly."""
    with pytest.raises(RuntimeError, match="stop at GitHub"):
        commands[command]("o/r", auth_token="sample-sentinel")
    token = github.call_args.kwargs["auth_token"]
    assert isinstance(token, str)
    assert token == "sample-sentinel"


@pytest.mark.parametrize("date", ["garbage", "2023-13-45", "9" * 30])
def test_invalid_date_is_ignored_with_warning(date):
    """Unparsable text, an impossible date and an out-of-bounds one all count as no date."""
    with pytest.warns(UserWarning, match=f"invalid date format for input: {date}"):
        assert convert_date(date) is None


@mock.patch("repo_stats.cli.SHOW_FIGURES", False)
def test_analysis_finishes_with_invalid_date(temp_output_with_cache):
    """An invalid time bound warns and leaves the analysis without that bound."""
    with pytest.warns(UserWarning, match="invalid date format for input: garbage"):
        run_cli(
            f"analyze Borda/pyRepoStats --output_path {temp_output_with_cache} --date_from garbage --users_summary+ all"
        )
    assert Path(temp_output_with_cache, "github_Borda-pyRepoStats_users-summary.csv").is_file()


@pytest.mark.parametrize(
    "cli_args",
    [
        # The + suffix (e.g., --users_summary+, --user_comments+) is jsonargparse syntax
        # for appending to list arguments. It allows passing multiple values:
        # --user_comments+ D --user_comments+ W (creates list ["D", "W"])
        '--min_contribution 2 --users_summary+ "all"',
        "--min_contribution 2 --user_comments+ D",
        "--min_contribution 1 --user_comments+ W",
        "--min_contribution 1 --user_comments+ W --user_comments+ issue",
        "--min_contribution 1 --user_comments+ D --user_comments+ W --user_comments+ pr",
    ],
)
@mock.patch("repo_stats.cli.SHOW_FIGURES", False)
def test_offline_github(cli_args, temp_output_with_cache):
    """Test CLI with offline mode using cached data."""
    run_cli(f"analyze Borda/pyRepoStats --output_path {temp_output_with_cache} {cli_args}")


@mock.patch("repo_stats.cli.SHOW_FIGURES", False)
@mock.patch("repo_stats.hosts.github.shutil.which", autospec=True, return_value="/usr/bin/gh")
@mock.patch("repo_stats.hosts.github.subprocess.run", autospec=True)
def test_offline_analysis_does_not_read_gh_credentials(run, which_mock, temp_output_with_cache, monkeypatch):
    """Analyze cached data without invoking the GitHub credential helper."""
    for name in ("GH_API_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    analyze("Borda/pyRepoStats", output_path=temp_output_with_cache)
    run.assert_not_called()


@mock.patch("repo_stats.cli.fetch_indexed_dependents", new=mock.Mock(return_value=[]))
@mock.patch("repo_stats.cli.GitHub", autospec=True)
def test_dependents_command_passes_options(github, tmp_path):
    """The command line reaches the host with both types and the page limit, without a token or a code search."""
    host = github.return_value
    host.configure_mock(HOST_NAME="github", output_path=str(tmp_path), repo_name="o/r")
    host.name = "o-r"
    host.fetch_dependents.return_value = DependentsList([], is_complete=True)
    run_cli(f"dependents o/r --output_path {tmp_path} --type all --max_pages 2")
    assert github.call_args.kwargs["resolve_auth"] is False
    assert host.fetch_dependents.call_args_list == [
        mock.call("repository", max_pages=2),
        mock.call("package", max_pages=2),
    ]
    host.search_dependents.assert_not_called()


def test_unknown_timeline_option_is_refused(temp_output_with_cache, capsys):
    """An unknown granularity or item type is a usage error that names the valid values."""
    with pytest.raises(SystemExit, match="^2$"):
        run_cli(
            f"analyze Borda/pyRepoStats --output_path {temp_output_with_cache} --user_comments+ W --user_comments+ bug"
        )
    assert "'issue', 'pr', 'all'" in " ".join(capsys.readouterr().err.split())


@pytest.mark.parametrize("n_users", [2, 25])
def test_timeline_series_remain_visible_on_white(n_users):
    """Keep contribution series distinguishable and visible against the chart background."""
    data = pd.DataFrame({f"user{i}": [1, 2] for i in range(n_users)}, index=["2024-01", "2024-02"])
    fig, _ = draw_comments_timeline(data)
    colors = [collection.get_facecolor()[0][:3] for collection in fig.axes[0].collections]
    assert len(colors) == n_users
    assert len({tuple(color) for color in colors}) == n_users
    assert all(max(abs(1 - component) for component in color) > 0.15 for color in colors)
    plt.close(fig)


@pytest.mark.skipif(
    not os.getenv("GH_API_TOKEN"),
    reason="requires GH_API_TOKEN environment variable for online tests",
)
@mock.patch("repo_stats.cli.SHOW_FIGURES", False)
def test_online_github(tmp_path):
    """Test CLI with online mode (requires token)."""
    run_cli(f"scrape Borda/pyRepoStats --output_path {tmp_path}")
