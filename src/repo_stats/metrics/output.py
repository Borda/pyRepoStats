"""Output path safety, atomic writes and the GitHub step outputs and summary."""

import os
import secrets
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from repo_stats.metrics.common import MetricsError


def workspace_root(env: Mapping[str, str]) -> Path:
    """Return the real workspace root: ``GITHUB_WORKSPACE``, or the current directory outside Actions."""
    return Path(os.path.realpath(env.get("GITHUB_WORKSPACE") or os.getcwd()))


def resolve_output(output: str, workspace: Path) -> tuple[Path, str]:
    """Validate ``output`` and resolve it inside the workspace.

    The path must be relative, have no ``..`` segment, contain no symlink below the workspace root and no component
    named ``.git`` (compared case-insensitively on the given and on the resolved path), and none of its resolved
    ancestors may be the workspace's ``.git`` directory itself (file identity, so case aliases are caught). Any other
    string is a legal file name, one that looks like shell text included.

    Args:
        output: The ``output`` input.
        workspace: Real workspace root.

    Returns:
        The absolute target and its normalized workspace-relative POSIX path (the ``path`` step output).

    Raises:
        MetricsError: If the path breaks a rule above.
    """
    if not output or output.startswith("/") or os.path.isabs(output):
        msg = "output must be a relative path inside the workspace"
        raise MetricsError(msg)
    parts = PurePosixPath(output).parts
    if not parts or output.endswith("/") or ".." in output.split("/"):
        msg = "output must name a file (no trailing slash) and have no .. segment"
        raise MetricsError(msg)
    if any(part.lower() == ".git" for part in parts):
        msg = "output must not point into git metadata"
        raise MetricsError(msg)
    relative = PurePosixPath(*parts)
    current = workspace
    for part in parts:
        current = current / part
        if current.is_symlink():
            msg = "output must not pass through a symbolic link"
            raise MetricsError(msg)
    target = Path(os.path.realpath(workspace / relative))
    if not target.is_relative_to(workspace) or target == workspace:
        msg = "output must resolve inside the workspace"
        raise MetricsError(msg)
    if any(part.lower() == ".git" for part in target.relative_to(workspace).parts):
        msg = "output must not point into git metadata"
        raise MetricsError(msg)
    _reject_workspace_git(target, workspace)
    if target.is_dir():
        msg = "output is a directory"
        raise MetricsError(msg)
    return workspace / relative, relative.as_posix()


def _reject_workspace_git(target: Path, workspace: Path) -> None:
    """Reject a target that is, or lies below, the workspace's ``.git`` directory (by file identity)."""
    git_dir = workspace / ".git"
    if not git_dir.exists():
        return
    for candidate in (target, *target.parents):
        if candidate == workspace:
            return
        if candidate.exists() and os.path.samefile(candidate, git_dir):
            msg = "output must not point into git metadata"
            raise MetricsError(msg)


def write_atomic(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (temporary file beside it, then replace).

    Raises:
        MetricsError: If the directory or the file cannot be written.
    """
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
        temporary.chmod(0o644)
        os.replace(temporary, path)
    except OSError as error:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        msg = f"could not write the output file ({type(error).__name__})"
        raise MetricsError(msg) from error


def unchanged(path: Path, text: str) -> bool:
    """Tell whether ``path`` already holds exactly ``text``."""
    try:
        return path.read_bytes() == text.encode("utf-8")
    except OSError:
        return False


def set_outputs(env: Mapping[str, str], values: Mapping[str, str]) -> None:
    """Write step outputs to ``GITHUB_OUTPUT`` in the delimiter form with a random delimiter.

    Without ``GITHUB_OUTPUT`` the outputs are printed to standard error instead.
    """
    target = env.get("GITHUB_OUTPUT")
    if not target:
        for name, value in values.items():
            print(f"output {name}={value}", file=sys.stderr)
        return
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        for name, value in values.items():
            delimiter = f"ghadelimiter_{secrets.token_hex(16)}"
            handle.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")


def write_summary(env: Mapping[str, str], lines: Sequence[str]) -> None:
    """Append the summary text to ``GITHUB_STEP_SUMMARY``, or print it to standard error when that is unset."""
    text = "\n".join(lines) + "\n"
    target = env.get("GITHUB_STEP_SUMMARY")
    if not target:
        print(text, file=sys.stderr, end="")
        return
    try:
        with open(target, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError as error:
        print(f"warning: could not write the step summary ({type(error).__name__})", file=sys.stderr)
