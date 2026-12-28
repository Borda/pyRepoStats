"""Output file writes, step outputs and the step summary: atomic replace, cleanup on failure, delimiter form."""

import os
import re
import subprocess
from pathlib import Path
from unittest import mock

import pytest
from conftest import POSIX_ONLY

from repo_stats.metrics.common import MetricsError
from repo_stats.metrics.output import (
    literal_pathspec,
    resolve_output,
    set_outputs,
    workspace_root,
    write_atomic,
    write_summary,
)

_ENTRY = re.compile(
    r"(?P<name>[^<\n]+)<<(?P<delimiter>ghadelimiter_[0-9a-f]{32})\n(?P<value>.*?)\n(?P=delimiter)\n", re.S
)


def entries(text: str) -> list[tuple[str, str, str]]:
    """Parse the delimiter form into ``(name, delimiter, value)`` triples, requiring that nothing else is present."""
    found = [(m["name"], m["delimiter"], m["value"]) for m in _ENTRY.finditer(text)]
    assert "".join(f"{n}<<{d}\n{v}\n{d}\n" for n, d, v in found) == text
    return found


# ---- write_atomic --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "out.svg",
        "assets/deep/out.svg",  # missing parent directories are created
        # 255 bytes: the temporary name must not be built from it
        pytest.param("a" * 251 + ".svg", marks=POSIX_ONLY, id="basename-at-name-limit"),
    ],
)
def test_write_atomic_writes_exact_utf8_text_with_lf_newlines(tmp_path: Path, name: str) -> None:
    target = tmp_path / name
    write_atomic(target, "a\nb · c – d\n")
    assert target.read_bytes() == "a\nb · c – d\n".encode()


def test_write_atomic_replaces_existing_file_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    target = tmp_path / "out.svg"
    target.write_text("old", encoding="utf-8")
    write_atomic(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    assert list(tmp_path.iterdir()) == [target]


@POSIX_ONLY
def test_write_atomic_file_is_world_readable(tmp_path: Path) -> None:
    target = tmp_path / "out.svg"
    write_atomic(target, "x")
    assert target.stat().st_mode & 0o777 == 0o644


def test_write_atomic_onto_directory_raises_metrics_error_and_removes_temporary_file(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.mkdir()
    with pytest.raises(MetricsError, match="could not write the output file"):
        write_atomic(target, "x")
    assert list(tmp_path.iterdir()) == [target]
    assert list(target.iterdir()) == []


@mock.patch("repo_stats.metrics.output.os.replace", autospec=True, side_effect=PermissionError("denied"))
def test_write_atomic_failing_replace_removes_temporary_file(replace_mock: mock.Mock, tmp_path: Path) -> None:
    target = tmp_path / "out.svg"
    target.write_text("old", encoding="utf-8")
    with pytest.raises(MetricsError, match=r"could not write the output file \(PermissionError\)"):
        write_atomic(target, "x")
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_text(encoding="utf-8") == "old"


def test_write_atomic_parent_that_is_a_file_raises_metrics_error(tmp_path: Path) -> None:
    (tmp_path / "blocker").write_text("file", encoding="utf-8")
    with pytest.raises(MetricsError, match="could not write the output file"):
        write_atomic(tmp_path / "blocker" / "out.svg", "x")


@POSIX_ONLY
def test_write_atomic_refuses_a_directory_swapped_for_a_symlink_after_validation(tmp_path: Path) -> None:
    workspace, elsewhere = tmp_path.resolve() / "workspace", tmp_path.resolve() / "elsewhere"
    (workspace / "assets").mkdir(parents=True)
    elsewhere.mkdir()
    target, _ = resolve_output("assets/a.svg", workspace)
    (workspace / "assets").rmdir()
    (workspace / "assets").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(MetricsError, match="symbolic link"):
        write_atomic(target, "x")
    assert list(elsewhere.iterdir()) == []


def test_resolve_output_rejects_existing_directory(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    with pytest.raises(MetricsError, match="directory"):
        resolve_output("assets", workspace_root({"GITHUB_WORKSPACE": str(tmp_path)}))


@POSIX_ONLY
def test_resolve_output_rejects_fifo(tmp_path: Path) -> None:
    """Reading a FIFO blocks for ever, so it must be refused before any read."""
    os.mkfifo(tmp_path / "pipe.svg")
    with pytest.raises(MetricsError, match="not a regular file"):
        resolve_output("pipe.svg", workspace_root({"GITHUB_WORKSPACE": str(tmp_path)}))


# ---- literal_pathspec ----------------------------------------------------------------------------------------------


@POSIX_ONLY
@pytest.mark.parametrize("name", [":x.svg", "x*.svg", "[x].svg"])
def test_literal_pathspec_stages_only_named_file(tmp_path: Path, name: str) -> None:
    """Each name also matches ``x.svg`` when Git reads it as a pattern, so a plain path would stage that file."""
    (tmp_path / "x.svg").write_text("other", encoding="utf-8")
    (tmp_path / name).write_text("stats", encoding="utf-8")
    # without inherited `GIT_*`, as a hook gets them, so that git cannot write to the repository of the caller
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(tmp_path)], env=env, timeout=60, check=True)
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "add", "--", literal_pathspec(name)], env=env, timeout=60, check=True)
    assert subprocess.check_output([*git, "ls-files", "-z"], env=env, timeout=60) == f"{name}\0".encode()


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("a,b.svg", id="comma"),
        pytest.param("a\nb.svg", id="newline"),
        pytest.param("a.svg ", id="trailing-space"),
        pytest.param("a.svg\ufeff", id="trailing-byte-order-mark"),
    ],
)
def test_literal_pathspec_refuses_path_changed_by_list_parsing(path: str) -> None:
    """The pull request action splits and trims its list, so such a path would arrive as other file names."""
    with pytest.raises(MetricsError, match="must not hold a comma or a newline, or end in white space"):
        literal_pathspec(path)


# ---- set_outputs ---------------------------------------------------------------------------------------------------


def test_set_outputs_appends_delimiter_form_with_random_delimiters(tmp_path: Path) -> None:
    target = tmp_path / "gh_output"
    target.write_text("existing<<EOF\nkept\nEOF\n", encoding="utf-8")
    set_outputs({"GITHUB_OUTPUT": str(target)}, {"changed": "true", "path": "assets/a.svg"})
    set_outputs({"GITHUB_OUTPUT": str(target)}, {"changed": "false"})
    text = target.read_text(encoding="utf-8")
    assert text.startswith("existing<<EOF\nkept\nEOF\n")
    found = entries(text.removeprefix("existing<<EOF\nkept\nEOF\n"))
    assert [(name, value) for name, _, value in found] == [
        ("changed", "true"),
        ("path", "assets/a.svg"),
        ("changed", "false"),
    ]
    assert len({delimiter for _, delimiter, _ in found}) == 3


@pytest.mark.parametrize("value", [pytest.param("a\nb=c\nEOF", id="multi-line"), pytest.param("é·–.svg", id="utf8")])
def test_set_outputs_keeps_value_inside_its_delimiter_as_utf8_with_lf_only(tmp_path: Path, value: str) -> None:
    target = tmp_path / "gh_output"
    set_outputs({"GITHUB_OUTPUT": str(target)}, {"path": value})
    raw = target.read_bytes()
    assert b"\r" not in raw
    ((name, _, found),) = entries(raw.decode("utf-8"))
    assert (name, found) == ("path", value)


@pytest.mark.parametrize("env", [{}, {"GITHUB_OUTPUT": ""}])
def test_set_outputs_without_target_prints_to_stderr(
    env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    set_outputs(env, {"changed": "true", "path": "a.svg"})
    captured = capsys.readouterr()
    assert captured.err == "output changed=true\noutput path=a.svg\n"
    assert captured.out == ""
    assert list(tmp_path.iterdir()) == []


# ---- write_summary -------------------------------------------------------------------------------------------------


def test_write_summary_appends_lines_with_trailing_newline(tmp_path: Path) -> None:
    target = tmp_path / "summary.md"
    target.write_bytes(b"# earlier\n")  # text mode would write CRLF on Windows and the bytes below are exact
    write_summary({"GITHUB_STEP_SUMMARY": str(target)}, ["- one", "- two · é"])
    write_summary({"GITHUB_STEP_SUMMARY": str(target)}, ["- three"])
    assert target.read_bytes() == "# earlier\n- one\n- two · é\n- three\n".encode()


@pytest.mark.parametrize("env", [{}, {"GITHUB_STEP_SUMMARY": ""}])
def test_write_summary_without_target_prints_to_stderr(env: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
    write_summary(env, ["- one", "- two"])
    captured = capsys.readouterr()
    assert captured.err == "- one\n- two\n"
    assert captured.out == ""


def test_write_summary_unwritable_target_warns_without_raising_or_leaking_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unwritable = tmp_path / "secret-dir-name"
    unwritable.mkdir()
    write_summary({"GITHUB_STEP_SUMMARY": str(unwritable)}, ["- one"])
    err = capsys.readouterr().err
    assert err.startswith("warning: could not write the step summary (")
    assert "secret-dir-name" not in err


# ---- resolve_output and the file system ----------------------------------------------------------------------------


@mock.patch.object(Path, "is_symlink", autospec=True, side_effect=OSError("name too long"))
def test_resolve_output_reports_file_system_error(link_mock: mock.Mock, tmp_path: Path) -> None:
    with pytest.raises(MetricsError, match=r"output cannot be used \(OSError\)"):
        resolve_output("a.svg", tmp_path)


@mock.patch("repo_stats.metrics.output.os.path.samefile", autospec=True, return_value=True)
def test_resolve_output_rejects_other_name_of_git_directory(samefile_mock: mock.Mock, tmp_path: Path) -> None:
    """A file system may reach the git directory through a name that does not spell it, as a Windows short name."""
    workspace = workspace_root({"GITHUB_WORKSPACE": str(tmp_path)})
    (workspace / ".git").mkdir()
    (workspace / "alias").mkdir()  # not ``GIT~1``: Windows already gives the git directory that name
    with pytest.raises(MetricsError, match="git metadata"):
        resolve_output("alias/config", workspace)
