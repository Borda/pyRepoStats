"""Output path safety, atomic writes and the GitHub step outputs and summary."""

import contextlib
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

from repo_stats.metrics.common import MetricsError

# Fixed and short so the temporary name never depends on the output basename (which may be near NAME_MAX); the random
# part ``tempfile`` adds keeps it unique, and it sits in the target's directory so ``os.replace`` stays atomic.
_TEMPORARY_PREFIX = ".repo-stats-"

# What the `add-paths` input of peter-evans/create-pull-request separates paths at, or trims from the end of one.
_LOST_IN_PATH_LIST = re.compile(r"[,\n]|[\s\ufeff]\Z")


def workspace_root(env: Mapping[str, str]) -> Path:
    """Return the real workspace root: ``GITHUB_WORKSPACE``, or the current directory outside Actions."""
    return Path(os.path.realpath(env.get("GITHUB_WORKSPACE") or os.getcwd()))


def resolve_output(output: str, workspace: Path) -> tuple[Path, str]:
    """Validate ``output`` and resolve it inside the workspace.

    The path must be relative, have no ``..`` segment, contain no symlink below the workspace root and no component
    named ``.git`` (compared case-insensitively on the given and on the resolved path), and none of its resolved
    ancestors may be the workspace's ``.git`` directory itself (file identity, so case aliases are caught). Any other
    string is a legal file name, one that looks like shell text included. An existing target must be a regular file.

    Args:
        output: The ``output`` input.
        workspace: Real workspace root.

    Returns:
        The absolute target and its normalized workspace-relative POSIX path (the ``path`` step output).

    Raises:
        MetricsError: If the path breaks a rule above, or the file system cannot examine it.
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
    try:
        _check_on_disk(relative, workspace)
    except OSError as error:  # a name the file system refuses, for example one that is too long
        msg = f"output cannot be used ({type(error).__name__})"
        raise MetricsError(msg) from error
    return workspace / relative, relative.as_posix()


def literal_pathspec(path: str) -> str:
    """Return the Git pathspec that names exactly the file ``path``, as one entry of a path list.

    Git reads a leading ``:`` and the characters ``*``, ``?`` and ``[`` of a plain path as a pattern, so such a path
    can name another file. The result is meant for the ``add-paths`` input of the pull request action, which splits
    its value at commas and newlines and trims each part.

    Args:
        path: Normalized path from :func:`resolve_output`.

    Returns:
        The path marked as literal.

    Raises:
        MetricsError: If the path holds a comma or a newline, or ends in white space, so the list would change it.

    Examples:
        >>> literal_pathspec("assets/repo-stats.svg")
        ':(literal)assets/repo-stats.svg'
    """
    if _LOST_IN_PATH_LIST.search(path):
        msg = "output must not hold a comma or a newline, or end in white space, to be committed by the workflow"
        raise MetricsError(msg)
    return f":(literal){path}"


def _check_on_disk(relative: PurePosixPath, workspace: Path) -> None:
    """Apply the path rules that depend on what already exists in the workspace."""
    parts = relative.parts
    _reject_symlinks(workspace.joinpath(*parts[:i]) for i in range(1, len(parts) + 1))
    # from Python 3.14 on, the `Path` tests below answer False on any error, so ask once in a way that reports it
    with contextlib.suppress(FileNotFoundError):
        os.lstat(workspace / relative)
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
    if target.exists() and not target.is_file():  # reading a pipe would block the run
        msg = "output exists and is not a regular file"
        raise MetricsError(msg)


def _reject_symlinks(candidates: Iterable[Path]) -> None:
    """Reject the first candidate that is a symbolic link."""
    for candidate in candidates:
        if candidate.is_symlink():
            msg = "output must not pass through a symbolic link"
            raise MetricsError(msg)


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


def write_atomic(path: Path, text: str, before_replace: Callable[[], None] | None = None) -> None:
    """Write ``text`` to ``path`` atomically (temporary file beside it, then replace).

    ``before_replace`` runs once the new content is on disk and before it takes the place of ``path``; when it raises,
    ``path`` stays as it was.

    ``path`` is expected to come from :func:`resolve_output`, whose workspace root is already fully resolved, so no
    component of an acceptable ``path`` is a symbolic link. The no-symlink check is repeated here immediately before the
    directories are created and again before the temporary file is created, which shortens the window between
    validation and write but does not close it: the check and the write still go by name. The workspace is assumed to
    have a single writer (this process) while a run is in flight; a concurrent local actor that can swap a directory
    for a symbolic link between the last check and the write is outside the threat model.

    Raises:
        MetricsError: If a component of ``path`` is a symbolic link, or the directory or the file cannot be written.
    """
    temporary: Path | None = None
    try:
        _reject_symlinks((path, *path.parents))
        path.parent.mkdir(parents=True, exist_ok=True)
        _reject_symlinks((path, *path.parents))
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", prefix=_TEMPORARY_PREFIX, suffix=".tmp", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
        temporary.chmod(0o644)
        if before_replace is not None:
            before_replace()
        os.replace(temporary, path)
    except OSError as error:
        msg = f"could not write the output file ({type(error).__name__})"
        raise MetricsError(msg) from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)  # already gone after a successful replace


def unchanged(path: Path, text: str) -> bool:
    """Tell whether ``path`` already holds exactly ``text``."""
    try:
        return path.read_bytes() == text.encode("utf-8")
    except OSError:
        return False


def set_outputs(env: Mapping[str, str], values: Mapping[str, str]) -> None:
    """Write step outputs to ``GITHUB_OUTPUT`` in the delimiter form with a random delimiter.

    Without ``GITHUB_OUTPUT`` the outputs are printed to standard error instead.

    Raises:
        MetricsError: If ``GITHUB_OUTPUT`` cannot be written.
    """
    target = env.get("GITHUB_OUTPUT")
    if not target:
        for name, value in values.items():
            print(f"output {name}={value}", file=sys.stderr)
        return
    try:
        with open(target, "a", encoding="utf-8", newline="\n") as handle:
            for name, value in values.items():
                delimiter = f"ghadelimiter_{secrets.token_hex(16)}"
                handle.write(f"{name}<<{delimiter}\n{value}\n{delimiter}\n")
    except OSError as error:
        msg = f"could not write the step outputs ({type(error).__name__})"
        raise MetricsError(msg) from error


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
