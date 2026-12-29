"""Input validation, hostile values and rendering safety (every input is data, never shell text)."""

from datetime import date
from unittest import mock

import defusedxml.ElementTree as ET
import pytest
from conftest import PACKAGE, POSIX_ONLY, REPO, Harness

from repo_stats.metrics import main
from repo_stats.metrics.common import Metric
from repo_stats.metrics.inputs import parse_options
from repo_stats.metrics.render import DEFAULT_COLORS

HOSTILE_TITLE = "a\"b'c <script>alert(1)</script> & $(id) `x` ${HOME}"


_CONTROL = "holds a control or non-XML character"


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        pytest.param("--title=a\nb", f"title {_CONTROL}", id="title-newline"),
        pytest.param("--title=a\x00b", f"title {_CONTROL}", id="title-nul"),
        pytest.param("--title=a\x85b", f"title {_CONTROL}", id="title-c1"),
        pytest.param("--title=a￾b", f"title {_CONTROL}", id="title-non-xml"),
        pytest.param("--output=a\nb.svg", f"output {_CONTROL}", id="output-newline"),
        pytest.param("--package=a\nb", f"package {_CONTROL}", id="package-newline"),
        pytest.param("--repository=a\n/b", f"repository {_CONTROL}", id="repository-newline"),
        pytest.param("--show=stars\n", f"show {_CONTROL}", id="show-newline"),
        pytest.param("--output=../x.svg", "no .. segment", id="parent"),
        pytest.param("--output=a/../../x.svg", "no .. segment", id="nested-parent"),
        pytest.param("--output=inside/../x.svg", "no .. segment", id="parent-staying-inside"),
        pytest.param("--output=/etc/x.svg", "must be a relative path", id="absolute"),
        pytest.param("--output=.git/config", "git metadata", id="git"),
        pytest.param("--output=.GIT/config", "git metadata", id="git-upper"),
        pytest.param("--output=.Git/x/y.svg", "git metadata", id="git-mixed"),
        pytest.param("--output=sub/.GIT/hooks/x", "git metadata", id="nested-git-upper"),
        pytest.param("--output=other/.git/config", "git metadata", id="nested-git"),
        pytest.param("--output=..", "no .. segment", id="dot-dot"),
        pytest.param("--output=.", "must name a file", id="dot"),
        pytest.param("--output=assets/", "must name a file", id="trailing-slash"),
    ],
)
def test_hostile_values_rejected_before_any_write(
    harness: Harness, capsys: pytest.CaptureFixture[str], arg: str, message: str
) -> None:
    harness.script_ok()
    (harness.workspace / ".git").mkdir()
    (harness.workspace / "inside").mkdir()
    assert harness.run(arg) == 1
    assert message in capsys.readouterr().err
    assert harness.outputs() == {}
    assert not harness.svg.exists()
    assert harness.server.requests == []


def test_control_character_in_token_rejected(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    assert harness.run(REPO_STATS_TOKEN="t\nx") == 1
    assert f"token {_CONTROL}" in capsys.readouterr().err
    assert harness.server.requests == []


@POSIX_ONLY
@pytest.mark.parametrize("output", ["link.svg", "linkdir/x.svg", "gitlink/config"])
def test_symlinked_output_and_ancestor_rejected(
    harness: Harness, capsys: pytest.CaptureFixture[str], output: str
) -> None:
    harness.script_ok()
    real = harness.workspace / "real"  # every link stays inside the workspace: only the link rule can refuse it
    real.mkdir()
    (harness.workspace / ".git").mkdir()
    (harness.workspace / "link.svg").symlink_to(real / "x.svg")
    (harness.workspace / "linkdir").symlink_to(real, target_is_directory=True)
    (harness.workspace / "gitlink").symlink_to(harness.workspace / ".git", target_is_directory=True)
    assert harness.run(f"--output={output}") == 1
    assert "symbolic link" in capsys.readouterr().err
    assert not list(real.iterdir())
    assert harness.server.requests == []


@POSIX_ONLY
def test_over_long_output_name_returns_failure(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run("--output=" + "a" * 300 + ".svg") == 1
    assert "output cannot be used" in capsys.readouterr().err


@mock.patch("repo_stats.metrics.run.render_svg", autospec=True, side_effect=RuntimeError("detail"))
def test_unexpected_failure_returns_status_without_detail(
    render_mock: mock.Mock, harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.script_ok()
    assert harness.run() == 1
    assert "error: unexpected failure (RuntimeError)\n" in capsys.readouterr().err


@pytest.mark.parametrize(
    "name",
    [
        "$(id).svg",
        pytest.param('a"b.svg', marks=POSIX_ONLY),
        "a b;c.svg",
        "-rf.svg",
        pytest.param(":(glob)x.svg", marks=POSIX_ONLY),
    ],
)
def test_shell_looking_output_names_are_literal_file_names(harness: Harness, name: str) -> None:
    harness.script_ok()
    assert harness.run(f"--output={name}") == 0
    assert harness.outputs()["path"] == name
    assert (harness.workspace / name).is_file()


def test_output_path_is_normalized(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run("--output=./a//b.svg") == 0
    assert harness.outputs()["path"] == "a/b.svg"


def test_hostile_title_is_escaped_and_svg_parses(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--title={HOSTILE_TITLE}") == 0
    text = harness.read_svg()
    root = ET.fromstring(text)
    assert "<script" not in text
    assert next(e for e in root if e.tag.endswith("title")).text == HOSTILE_TITLE
    assert "$(id)" in text  # rendered as text, nothing executed


@pytest.mark.parametrize("color", ["red;x", "#12", "#12345g", "url(#x)", "var(--a)", "rgb(1,2,3)", 'red" onload="x'])
def test_invalid_background_rejected(harness: Harness, capsys: pytest.CaptureFixture[str], color: str) -> None:
    harness.script_ok()
    assert harness.run(f"--background={color}") == 1
    assert "background must be #rgb" in capsys.readouterr().err
    assert harness.server.requests == []


@pytest.mark.parametrize(
    ("colors", "message"),
    [
        pytest.param('{"stars": "red;x"}', "colors.stars must be #rgb", id="unsafe-value"),
        pytest.param('{"used_by": "url(#x)"}', "colors.used_by must be #rgb", id="function-value"),
        pytest.param('{"downloads": "#12345g"}', "colors.downloads must be #rgb", id="bad-hex"),
        pytest.param('{"stars": ""}', "colors.stars must be a color string", id="empty-value"),
        pytest.param('{"stars": 7}', "colors.stars must be a color string", id="number-value"),
        pytest.param('{"forks": "red"}', "unknown series 'forks'", id="unknown-series"),
        pytest.param('{"stars": "red", "stars": "blue"}', "'stars' more than once", id="duplicate-series"),
        pytest.param('["red"]', "colors must be a JSON object", id="list"),
        pytest.param("red", "colors must be a JSON object", id="not-json"),
        pytest.param('{"stars": "red"', "colors must be a JSON object", id="truncated"),
        pytest.param("[" * 250 + "]" * 250, "colors must be a JSON object", id="deep-nesting"),
        pytest.param("[" * 499, "colors must be a JSON object", id="deep-nesting-truncated"),
        pytest.param('{"stars": "' + "a" * 600 + '"}', "colors must be at most 500 characters", id="too-long"),
        pytest.param(" " * 501, "colors must be at most 500 characters", id="too-long-blank"),
        pytest.param("\n" * 501, "colors must be at most 500 characters", id="too-long-newlines"),
        pytest.param('{"stars": "re\nd"}', "colors must be a JSON object", id="raw-newline-in-string"),
    ],
)
def test_invalid_colors_rejected(
    harness: Harness, capsys: pytest.CaptureFixture[str], colors: str, message: str
) -> None:
    harness.script_ok()
    assert harness.run(f"--colors={colors}") == 1
    assert message in capsys.readouterr().err
    assert harness.server.requests == []


@pytest.mark.parametrize("color", ["#abc", "#A1B2C3", "red", "navy", "transparent"])
def test_allowlisted_colors_accepted(harness: Harness, color: str) -> None:
    harness.script_ok()
    assert harness.run(f'--colors={{"stars": "{color}"}}', f"--background={color}") == 0
    ET.fromstring(harness.read_svg())


def test_colors_set_each_series_and_keep_the_others(harness: Harness) -> None:
    harness.script_ok()
    colors = '{\n  "stars": "#111111",\n  "downloads": "#333333"\n}'  # a block scalar of a workflow spans lines
    assert harness.run(f"--colors={colors}") == 0
    text = harness.read_svg()
    assert "#111111" in text
    assert "#333333" in text
    assert DEFAULT_COLORS[Metric.USED_BY] in text
    assert DEFAULT_COLORS[Metric.STARS] not in text


def test_colors_come_from_the_environment_and_the_command_line_wins(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run('--colors={"stars": "#222222"}', REPO_STATS_COLORS='{"stars": "#111111"}') == 0
    text = harness.read_svg()
    assert "#222222" in text
    assert "#111111" not in text


@pytest.mark.parametrize("repository", ["owner/..", "./x", "a/b/c", "a b/c", "owner", "/x", "a/.", "ow ner/x", "ü/x"])
def test_repository_grammar(harness: Harness, capsys: pytest.CaptureFixture[str], repository: str) -> None:
    harness.script_ok()
    assert harness.run() == 0  # a prior file and a healthy upstream leave the value as the only reason to fail
    harness.server.requests.clear()
    capsys.readouterr()
    assert harness.run(f"--repository={repository}") == 1
    assert harness.run("--render-only", f"--repository={repository}") == 1  # ignored inputs are still format-checked
    assert capsys.readouterr().err.count("repository must be owner/name") == 2
    assert harness.server.requests == []


def test_repository_is_required_when_fetching(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run(REPO_STATS_REPOSITORY="") == 1
    assert "repository is required" in capsys.readouterr().err
    assert harness.server.requests == []
    assert not harness.svg.exists()


_LIMIT = "history-limit must be an integer"
_PACKAGE = "package must be a valid PyPI project name"


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        pytest.param("--history-limit=0", _LIMIT, id="limit-zero"),
        pytest.param("--history-limit=2001", _LIMIT, id="limit-high"),
        pytest.param("--history-limit=x", _LIMIT, id="limit-text"),
        pytest.param("--history-limit=-3", _LIMIT, id="limit-negative"),
        pytest.param("--history-limit=١٢", _LIMIT, id="limit-non-ascii-digits"),
        pytest.param("--periods=0", "periods must be an integer", id="periods-zero"),
        pytest.param("--periods=201", "periods must be an integer", id="periods-high"),
        pytest.param("--frequency=fortnight", "frequency must be one of", id="frequency"),
        pytest.param("--theme=neon", "theme must be one of", id="theme"),
        pytest.param("--show=stars,forks", "show must be a comma-separated subset", id="show"),
        pytest.param("--package=bad name", _PACKAGE, id="package-space"),
        pytest.param("--package=-lead", _PACKAGE, id="package-leading-dash"),
        pytest.param("--render-only=maybe", "render-only must be exactly true or false", id="render-only"),
        pytest.param("--reset=yes", "reset must be exactly true or false", id="reset"),
        pytest.param("--title=" + "x" * 81, "title must be at most", id="title-too-long"),
    ],
)
def test_out_of_bounds_and_malformed_values_rejected(
    harness: Harness, capsys: pytest.CaptureFixture[str], arg: str, message: str
) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.server.requests.clear()
    capsys.readouterr()
    assert harness.run(arg) == 1
    assert harness.run("--render-only", arg) == 1
    assert capsys.readouterr().err.count(message) == 2
    assert harness.server.requests == []


def test_today_can_come_from_the_environment(harness: Harness) -> None:
    harness.script_ok()
    assert main([], harness.env(REPO_STATS_TEST_MODE="true", REPO_STATS_TEST_TODAY="2026-11-18")) == 0
    assert harness.state().history[-1].end == date(2026, 11, 15)


@pytest.mark.parametrize(
    "mode", [pytest.param({}, id="unset"), pytest.param({"REPO_STATS_TEST_MODE": "false"}, id="false")]
)
def test_today_variable_is_ignored_outside_test_mode(mode: dict[str, str]) -> None:
    """A production run that inherits the date variable still records the real date."""
    env = {"REPO_STATS_REPOSITORY": REPO, "REPO_STATS_TEST_TODAY": "2026-11-18", **mode}
    assert parse_options([], env).today is None


@pytest.mark.parametrize("today", ["2026-W48-1", "0001-01-01", "2026-13-01"])
def test_today_accepts_only_calendar_dates_from_1970(
    harness: Harness, capsys: pytest.CaptureFixture[str], today: str
) -> None:
    harness.script_ok()
    assert harness.run(today=today) == 1
    assert "--today must be YYYY-MM-DD from 1970 on" in capsys.readouterr().err
    assert harness.server.requests == []


@pytest.mark.parametrize(
    ("argv", "status"),
    [
        pytest.param(["--nope"], 1, id="unknown-option"),
        pytest.param(["--frequency"], 1, id="missing-value"),
        pytest.param(["--help"], 0, id="help"),
    ],
)
def test_argument_parser_exit_becomes_returned_status(harness: Harness, argv: list[str], status: int) -> None:
    assert main(argv, harness.env()) == status


def test_unwritable_step_outputs_fail_before_svg_changes(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run(GITHUB_OUTPUT=str(harness.workspace)) == 1  # a directory cannot be appended to
    assert "could not write the step outputs" in capsys.readouterr().err
    assert not harness.svg.exists()


def test_periods_above_default_window_but_within_limit_accepted_and_render_only_rules(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.script_ok()
    assert harness.run("--history-limit=10") == 0  # periods unset: smaller of default 12 and the limit
    assert harness.run("--periods=11", "--history-limit=10") == 1
    assert "periods (11) is greater than history-limit (10)" in capsys.readouterr().err
    assert harness.run("--periods=150", "--render-only") == 0  # render-only never compares periods with the limit


def test_show_hides_drawing_but_state_keeps_all_three(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}", "--show=downloads") == 0
    text = harness.read_svg()
    assert "USED BY" not in text
    assert "GITHUB STARS" not in text
    assert "WEEKLY DOWNLOADS" in text
    for needle in ('"used_by":7', '"stars":100', '"downloads":70'):
        assert needle in text


@pytest.mark.parametrize(
    ("theme", "needle"),
    [
        pytest.param("light", "#ffffff", id="light"),
        pytest.param("dark", "#0d1117", id="dark"),
        pytest.param("auto", "prefers-color-scheme: dark", id="auto"),
    ],
)
def test_theme_variants_embed_style_and_parse(harness: Harness, theme: str, needle: str) -> None:
    harness.script_ok()
    assert harness.run(f"--theme={theme}") == 0
    text = harness.read_svg()
    ET.fromstring(text)
    assert needle in text


def test_inputs_come_from_environment_and_argv_wins(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(REPO_STATS_TITLE="From env", REPO_STATS_OUTPUT="env.svg") == 0
    assert harness.outputs()["path"] == "env.svg"
    assert "From env" in (harness.workspace / "env.svg").read_text(encoding="utf-8")
    assert harness.run("--title=From argv", REPO_STATS_TITLE="From env", REPO_STATS_OUTPUT="env.svg") == 0
    assert "From argv" in (harness.workspace / "env.svg").read_text(encoding="utf-8")


def test_nothing_is_executed_by_hostile_inputs(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    harness.script_ok()
    monkeypatch.chdir(harness.workspace)
    assert harness.run("--title=$(touch ran-title)", "--output=$(touch ran-out).svg") == 0
    assert not (harness.workspace / "ran-title").exists()
    assert not (harness.workspace / "ran-out").exists()
    assert (harness.workspace / "$(touch ran-out).svg").is_file()


def test_missing_repository_says_how_to_set_it(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    assert harness.run(REPO_STATS_REPOSITORY="", GITHUB_REPOSITORY="") == 1
    assert "repository is required: set the `repository` input" in capsys.readouterr().err
