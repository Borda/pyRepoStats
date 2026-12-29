"""Steps of the reusable workflow ``publish-stats.yml``, run with the commands that the workflow file holds.

The workflow checks this repository out as ``repo-stats-action``, so the tests link it under that name.
"""

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
#: Catches a hang only.
TIMEOUT_SECONDS = 60
#: The workflow runs on Linux; its steps need bash and file names that Windows refuses.
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="needs bash and POSIX file names")


def step_script(name: str) -> str:
    """Return the shell script of the one step whose name contains ``name``."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/publish-stats.yml").read_text(encoding="utf-8"))
    (script,) = [step["run"] for step in workflow["jobs"]["publish"]["steps"] if name in step["name"]]
    return script


def run(command: list[str], cwd: Path, **env: str) -> str:
    """Run a command that must succeed, without the git configuration of this machine, and return its output."""
    # an inherited `GIT_DIR` or `GIT_INDEX_FILE`, as a hook gets them, would point git at the repository of the caller
    inherited = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    git_env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for role in ("AUTHOR", "COMMITTER"):
        git_env |= {f"GIT_{role}_NAME": "bot", f"GIT_{role}_EMAIL": "bot@example.com"}
    return subprocess.run(
        command,
        cwd=cwd,
        env={**inherited, **git_env, **env},
        stdout=subprocess.PIPE,
        encoding="utf-8",
        timeout=TIMEOUT_SECONDS,
        check=True,
    ).stdout


@pytest.mark.skipif(shutil.which("awk") is None, reason="needs awk")
@pytest.mark.parametrize(
    ("pull", "reported"),
    [
        pytest.param("open\t3.10\tabc", "3.10\n", id="other-branch-of-equal-number"),
        pytest.param("open\t3.1\tabc", "", id="same-branch"),
        pytest.param("closed\t3.10\tabc", "", id="closed-pull-request"),
    ],
)
def test_only_open_pull_request_into_other_branch_is_reported(pull: str, reported: str) -> None:
    """A run on ``3.1`` reports an open pull request into ``3.10``, although both names are the same number.

    A missed one would mix the histories of two branches in one pull request.
    """
    script = (ROOT / ".github/scripts/continue_from_pending.sh").read_text(encoding="utf-8")
    command = re.search(r'\$\((awk .+) <<< "\$pulls"\)', script)[1]
    argv = [part.replace("$BASE", "3.1") for part in shlex.split(command)]
    result = subprocess.run(
        argv, input=f"{pull}\n", capture_output=True, encoding="utf-8", timeout=TIMEOUT_SECONDS, check=True
    )
    assert result.stdout == reported


@POSIX_ONLY
def test_check_step_reports_normalized_path_and_literal_pathspec(tmp_path: Path) -> None:
    """The check step passes one spelling of ``output`` on, together with the pathspec for the pull request action."""
    (tmp_path / "repo-stats-action").symlink_to(ROOT, target_is_directory=True)
    (tmp_path / "stats").mkdir()
    (tmp_path / "python3").symlink_to(sys.executable)
    outputs = tmp_path / "outputs"
    path = os.pathsep.join([str(tmp_path), os.environ["PATH"]])
    run(
        ["bash", "-c", step_script("Check and normalize")],
        tmp_path,
        PATH=path,
        SVG="./:x.svg",
        GITHUB_OUTPUT=str(outputs),
    )
    written = re.findall(r"^(\w+)<<(\S+)\n(.*?)\n\2$", outputs.read_text(encoding="utf-8"), re.M | re.S)
    assert {name: value for name, _, value in written} == {"path": ":x.svg", "pathspec": ":(literal):x.svg"}


@POSIX_ONLY
@pytest.mark.parametrize("leftover", [pytest.param(False, id="no-branch"), pytest.param(True, id="leftover-branch")])
def test_file_merged_after_checkout_is_continued(tmp_path: Path, leftover: bool) -> None:
    """A pull request merged between the checkout and this step keeps its periods."""
    (tmp_path / "repo-stats-action").symlink_to(ROOT, target_is_directory=True)
    origin, checkout, tools = tmp_path / "origin", tmp_path / "stats", tmp_path / "tools"
    origin.mkdir()
    run(["git", "init", "-q", "-b", "main"], origin)
    (origin / "x.svg").write_text("old", encoding="utf-8")
    run(["git", "add", "x.svg"], origin)
    run(["git", "commit", "-q", "-m", "old"], origin)
    run(["git", "clone", "-q", str(origin), str(checkout)], tmp_path)
    (origin / "x.svg").write_text("merged", encoding="utf-8")
    run(["git", "commit", "-q", "-am", "merged"], origin)
    pulls = ""
    if leftover:
        run(["git", "branch", "repo-stats-update"], origin)
        pulls = "closed\tmain\t" + run(["git", "rev-parse", "repo-stats-update"], origin)
    tools.mkdir()
    (tools / "gh").write_text(f"#!/bin/sh\nprintf '%s' '{pulls}'\n", encoding="utf-8")
    (tools / "gh").chmod(0o755)

    run(
        ["bash", "-c", step_script("Continue from the SVG")],
        checkout,
        PATH=os.pathsep.join([str(tools), os.environ["PATH"]]),
        BASE="main",
        BRANCH="repo-stats-update",
        SVG="x.svg",
        GITHUB_REPOSITORY="acme/widget",
        GITHUB_REPOSITORY_OWNER="acme",
    )
    assert (checkout / "x.svg").read_text(encoding="utf-8") == "merged"


@POSIX_ONLY
def test_pending_svg_is_restored_without_touching_other_files(tmp_path: Path) -> None:
    """The step takes only the SVG from the update branch, even when Git would read its name as another file.

    As a plain pathspec, ``:x.svg`` names ``x.svg``, so the step would restore that file and lose the pending history.
    """
    (tmp_path / "repo-stats-action").symlink_to(ROOT, target_is_directory=True)
    origin, checkout, tools = tmp_path / "origin", tmp_path / "stats", tmp_path / "tools"
    origin.mkdir()
    run(["git", "init", "-q", "-b", "main"], origin)
    (origin / "x.svg").write_text("merged", encoding="utf-8")
    run(["git", "add", "x.svg"], origin)
    run(["git", "commit", "-q", "-m", "merged"], origin)
    run(["git", "clone", "-q", str(origin), str(checkout)], tmp_path)
    run(["git", "switch", "-q", "-c", "repo-stats-update"], origin)
    (origin / "x.svg").write_text("other", encoding="utf-8")
    (origin / ":x.svg").write_text("pending", encoding="utf-8")
    run(["git", "add", "--all"], origin)
    run(["git", "commit", "-q", "-m", "pending"], origin)
    tools.mkdir()
    (tools / "gh").write_text("#!/bin/sh\n", encoding="utf-8")  # the branch has no pull request yet
    (tools / "gh").chmod(0o755)

    run(
        ["bash", "-c", step_script("Continue from the SVG")],
        checkout,
        PATH=os.pathsep.join([str(tools), os.environ["PATH"]]),
        BASE="main",
        BRANCH="repo-stats-update",
        SVG=":x.svg",
        GITHUB_REPOSITORY="acme/widget",
        GITHUB_REPOSITORY_OWNER="acme",
    )
    assert run(["git", "status", "--porcelain"], checkout) == "A  :x.svg\n"
    assert (checkout / ":x.svg").read_text(encoding="utf-8") == "pending"
