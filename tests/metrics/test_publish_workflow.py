"""The shell steps of the reusable workflow, run against a local repository standing in for the remote."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import ACTION_PATH, POSIX_ONLY

pytestmark = POSIX_ONLY

WORKFLOW = ACTION_PATH / ".github" / "workflows" / "publish-stats.yml"


def step_commands() -> tuple[str, str]:
    """Return the commands of the workflow steps that switch to the stats branch and that publish."""
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish"]["steps"]
    switch, publish = (step["run"] for step in steps if "run" in step)
    return switch, publish


def shell(command: str, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Run a command in bash, isolated from the git configuration of the machine."""
    isolated = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_GLOBAL": os.devnull, **env}
    return subprocess.run(["bash", "-c", command], cwd=cwd, env=isolated, capture_output=True, text=True, timeout=60)


def git(cwd: Path, command: str) -> str:
    """Run one git command and return its output."""
    result = shell(f"git -c user.name=t -c user.email=t@example.com {command}", cwd)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A bare repository whose default branch holds one file."""
    bare, seed = tmp_path / "remote.git", tmp_path / "seed"
    bare.mkdir()
    seed.mkdir()
    git(bare, "init --bare --initial-branch=main")
    git(seed, "init --initial-branch=main")
    (seed / "README.md").write_text("code\n", encoding="utf-8")
    git(seed, "add README.md")
    git(seed, "commit -m code")
    git(seed, f"push {bare} main")
    return bare


@pytest.mark.parametrize(
    "earlier_commits",
    [pytest.param(0, id="branch-created"), pytest.param(1, id="branch-continued")],
)
def test_svg_is_published_alone_on_stats_branch(remote: Path, tmp_path: Path, earlier_commits: int) -> None:
    if earlier_commits:
        seed = tmp_path / "seed"
        git(seed, "switch --orphan repo-stats")
        (seed / "repo-stats.svg").write_text("<svg>old</svg>\n", encoding="utf-8")
        git(seed, "add repo-stats.svg")
        git(seed, "commit -m old")
        git(seed, f"push {remote} repo-stats")
    main_before = git(remote, "rev-parse main")
    git(tmp_path, f"clone --depth=1 file://{remote} stats")
    stats = tmp_path / "stats"
    switch, publish = step_commands()
    switched = shell(switch, stats, BRANCH="repo-stats")
    assert switched.returncode == 0, switched.stderr
    (stats / "repo-stats.svg").write_text("<svg>new</svg>\n", encoding="utf-8")  # what the action step leaves
    published = shell(publish, stats, BRANCH="repo-stats", SVG="stats/repo-stats.svg")
    assert published.returncode == 0, published.stderr
    assert git(remote, "ls-tree --name-only repo-stats") == "repo-stats.svg"
    assert git(remote, "show repo-stats:repo-stats.svg") == "<svg>new</svg>"
    assert git(remote, "rev-list --count repo-stats") == str(earlier_commits + 1)
    assert git(remote, "rev-parse main") == main_before


def test_failed_branch_lookup_does_not_start_new_history(remote: Path, tmp_path: Path) -> None:
    git(tmp_path, f"clone --depth=1 file://{remote} stats")
    stats = tmp_path / "stats"
    git(stats, f"remote set-url origin {tmp_path / 'gone.git'}")
    switch, _ = step_commands()
    assert shell(switch, stats, BRANCH="repo-stats").returncode != 0
    assert git(stats, "branch --show-current") == "main"
