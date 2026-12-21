"""The shell step of the reusable workflow, run against a local repository standing in for the remote."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import ACTION_PATH, POSIX_ONLY

pytestmark = POSIX_ONLY

WORKFLOW = ACTION_PATH / ".github" / "workflows" / "publish-stats.yml"


def shell(command: str, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Run a command in bash, isolated from the git configuration of the machine."""
    isolated = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_GLOBAL": os.devnull, **env}
    return subprocess.run(["bash", "-c", command], cwd=cwd, env=isolated, capture_output=True, text=True, timeout=60)


def git(cwd: Path, command: str) -> str:
    """Run one git command and return its output."""
    result = shell(f"git -c user.name=t -c user.email=t@example.com {command}", cwd)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def commit(seed: Path, name: str, content: str) -> None:
    """Commit one file in the seeding checkout."""
    (seed / name).write_text(content, encoding="utf-8")
    git(seed, f"add {name}")
    git(seed, f"commit -m {name}")


def continue_step() -> str:
    """Return the command of the only shell step of the workflow."""
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish"]["steps"]
    (command,) = (step["run"] for step in steps if "run" in step)
    return command


@pytest.fixture
def seed(tmp_path: Path) -> Path:
    """A checkout whose pushed default branch holds the merged SVG."""
    bare, work = tmp_path / "remote.git", tmp_path / "seed"
    bare.mkdir()
    work.mkdir()
    git(bare, "init --bare --initial-branch=main")
    git(work, "init --initial-branch=main")
    commit(work, "stats.svg", "merged\n")
    git(work, f"remote add origin {bare}")
    git(work, "push origin main")
    return work


def clone(tmp_path: Path) -> Path:
    """Check out the default branch as the workflow does."""
    git(tmp_path, f"clone --depth=1 file://{tmp_path / 'remote.git'} stats")
    return tmp_path / "stats"


@pytest.mark.parametrize(
    ("pending_file", "expected"),
    [
        pytest.param(None, "merged\n", id="no-pending-update"),
        pytest.param("stats.svg", "pending\n", id="pending-svg"),
        pytest.param("other.txt", "merged\n", id="pending-branch-without-svg"),
    ],
)
def test_run_continues_from_newest_svg(seed: Path, tmp_path: Path, pending_file: str | None, expected: str) -> None:
    if pending_file:
        git(seed, "switch --create repo-stats-update")
        commit(seed, pending_file, "pending\n")
        git(seed, "push origin repo-stats-update")
    stats = clone(tmp_path)
    result = shell(continue_step(), stats, BRANCH="repo-stats-update", SVG="stats.svg")
    assert result.returncode == 0, result.stderr
    assert (stats / "stats.svg").read_text(encoding="utf-8") == expected


def test_failed_branch_lookup_fails_step(seed: Path, tmp_path: Path) -> None:
    stats = clone(tmp_path)
    git(stats, f"remote set-url origin {tmp_path / 'gone.git'}")
    assert shell(continue_step(), stats, BRANCH="repo-stats-update", SVG="stats.svg").returncode != 0
