"""Input validation, hostile values and rendering safety (every input is data, never shell text)."""

import xml.etree.ElementTree as ET

import pytest
from conftest import PACKAGE, POSIX_ONLY, Harness

HOSTILE_TITLE = "a\"b'c <script>alert(1)</script> & $(id) `x` ${HOME}"


@pytest.mark.parametrize(
    "argv",
    [
        ["--title=a\nb"],
        ["--title=a\x00b"],
        ["--title=a\x85b"],
        ["--title=a￾b"],
        ["--output=a\nb.svg"],
        ["--package=a\nb"],
        ["--repository=a\n/b"],
        ["--show=stars\n"],
        ["--stars-color=#fff\n"],
        ["--output=../x.svg"],
        ["--output=a/../../x.svg"],
        ["--output=/etc/x.svg"],
        ["--output=.git/config"],
        ["--output=sub/.GIT/hooks/x"],
        ["--output=other/.git/config"],
        ["--output="],
        ["--output=."],
        ["--output=assets/"],
    ],
)
def test_hostile_values_rejected_before_any_write(harness: Harness, argv: list[str]) -> None:
    harness.script_ok()
    (harness.workspace / ".git").mkdir()
    code = harness.run(*argv) if argv != ["--output="] else harness.run("--output=..")
    assert code == 1
    assert harness.outputs() == {}
    assert not harness.svg.exists()
    assert harness.server.requests == []


def test_control_character_in_token_rejected(harness: Harness) -> None:
    assert harness.run(REPO_STATS_TOKEN="t\nx") == 1
    assert harness.server.requests == []


@POSIX_ONLY
def test_symlinked_output_and_ancestor_rejected(harness: Harness, tmp_path_factory: pytest.TempPathFactory) -> None:
    harness.script_ok()
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (harness.workspace / "link.svg").symlink_to(elsewhere / "x.svg")
    (harness.workspace / "linkdir").symlink_to(elsewhere, target_is_directory=True)
    assert harness.run("--output=link.svg") == 1
    assert harness.run("--output=linkdir/x.svg") == 1
    (harness.workspace / ".git").mkdir()
    (harness.workspace / "gitlink").symlink_to(harness.workspace / ".git", target_is_directory=True)
    assert harness.run("--output=gitlink/config") == 1
    assert not list(elsewhere.iterdir())
    assert harness.server.requests == []


def test_case_alias_of_git_directory_rejected(harness: Harness) -> None:
    harness.script_ok()
    (harness.workspace / ".git").mkdir()
    assert harness.run("--output=.GIT/config") == 1
    assert harness.run("--output=.Git/x/y.svg") == 1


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
    text = harness.svg.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    assert "<script" not in text
    assert next(e for e in root if e.tag.endswith("title")).text == HOSTILE_TITLE
    assert "$(id)" in text  # rendered as text, nothing executed


@pytest.mark.parametrize("color", ["red;x", "#12", "#12345g", "url(#x)", "var(--a)", "rgb(1,2,3)", 'red" onload="x'])
def test_invalid_colors_rejected(harness: Harness, color: str) -> None:
    assert harness.run(f"--stars-color={color}") == 1
    assert harness.run(f"--background={color}") == 1


@pytest.mark.parametrize("color", ["#abc", "#A1B2C3", "red", "navy", "transparent"])
def test_allowlisted_colors_accepted(harness: Harness, color: str) -> None:
    harness.script_ok()
    assert harness.run(f"--stars-color={color}", f"--background={color}") == 0
    ET.fromstring(harness.svg.read_text(encoding="utf-8"))


@pytest.mark.parametrize("repository", ["owner/..", "./x", "a/b/c", "a b/c", "owner", "/x", "a/.", "ow ner/x", "ü/x"])
def test_repository_grammar(harness: Harness, repository: str) -> None:
    assert harness.run(f"--repository={repository}") == 1
    assert harness.run("--render-only", f"--repository={repository}") == 1  # ignored inputs are still format-checked
    assert harness.server.requests == []


def test_render_only_needs_no_repository(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.server.requests.clear()
    assert harness.run("--render-only", "--stars-color=#112233", REPO_STATS_REPOSITORY="") == 0
    assert harness.server.requests == []
    assert "#112233" in harness.svg.read_text(encoding="utf-8")


def test_repository_is_required_when_fetching(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run(REPO_STATS_REPOSITORY="") == 1
    assert "repository is required" in capsys.readouterr().err
    assert harness.server.requests == []
    assert not harness.svg.exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["--history-limit=0"],
        ["--history-limit=2001"],
        ["--history-limit=x"],
        ["--history-limit=-3"],
        ["--history-limit=١٢"],
        ["--periods=0"],
        ["--periods=201"],
        ["--frequency=fortnight"],
        ["--theme=neon"],
        ["--show=stars,forks"],
        ["--package=bad name"],
        ["--package=-lead"],
        ["--render-only=maybe"],
        ["--reset=yes"],
        ["--title=" + "x" * 81],
    ],
)
def test_out_of_bounds_and_malformed_values_rejected(harness: Harness, argv: list[str]) -> None:
    assert harness.run(*argv) == 1
    assert harness.run("--render-only", *argv) == 1
    assert harness.server.requests == []


def test_periods_above_default_window_but_within_limit_accepted_and_render_only_rules(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run("--history-limit=10") == 0  # periods unset: smaller of default 12 and the limit
    assert harness.run("--periods=11", "--history-limit=10") == 1
    assert harness.run("--periods=150", "--render-only") == 0  # render-only never compares periods with the limit


def test_default_window_is_smaller_of_default_and_history_limit(harness: Harness) -> None:
    harness.script_ok()
    harness.run("--history-limit=1")
    assert harness.svg.read_text(encoding="utf-8").count('<text x="') > 0


def test_show_hides_drawing_but_state_keeps_all_three(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}", "--show=downloads") == 0
    text = harness.svg.read_text(encoding="utf-8")
    assert "USED BY" not in text
    assert "GITHUB STARS" not in text
    assert "WEEKLY DOWNLOADS" in text
    for needle in ('"used_by":7', '"stars":100', '"downloads":70'):
        assert needle in text


def test_theme_variants_embed_style_and_parse(harness: Harness) -> None:
    harness.script_ok()
    for theme, needle in (("light", "#ffffff"), ("dark", "#0d1117"), ("auto", "prefers-color-scheme: dark")):
        assert harness.run(f"--theme={theme}") == 0
        text = harness.svg.read_text(encoding="utf-8")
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
