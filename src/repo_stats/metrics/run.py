"""Orchestration of one run: read the prior SVG, fetch, record the period, render, write, report."""

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from repo_stats.metrics.common import MAX_NUMBER, MetricsError
from repo_stats.metrics.inputs import Options, parse_options
from repo_stats.metrics.output import (
    resolve_output,
    set_outputs,
    unchanged,
    workspace_root,
    write_atomic,
    write_summary,
)
from repo_stats.metrics.periods import DailyDownloads, completed_period
from repo_stats.metrics.render import render_svg
from repo_stats.metrics.sources import (
    GITHUB_API,
    Endpoints,
    HttpStatusError,
    RepositoryInfo,
    Requester,
    fetch_daily_downloads,
    fetch_repository,
    fetch_used_by,
    resolve_endpoints,
)
from repo_stats.metrics.stars_text import Rewrite, plan_rewrites
from repo_stats.metrics.state import (
    Record,
    State,
    UnreadablePriorFileError,
    max_state_bytes,
    read_prior_state,
    validate_state,
)


@dataclass
class Report:
    """Warnings and notes collected during a run, for the step summary."""

    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        """Record a warning and print it to standard error."""
        self.warnings.append(message)
        print(f"warning: {message}", file=sys.stderr)


def check_platform(env: Mapping[str, str], endpoints: Endpoints) -> None:
    """Refuse a GitHub Enterprise Server, where the default token would otherwise go to github.com.

    Only a validated loopback override of the GitHub API base (a test seam) skips the check.
    """
    api = env.get("GITHUB_API_URL")
    if api and api != GITHUB_API and not endpoints.api_overridden:
        msg = f"only github.com is supported, GITHUB_API_URL is {api!r}"
        raise MetricsError(msg)


def _v1_repository_problem(prior: State, repo: RepositoryInfo, lookup: Callable[[str], RepositoryInfo]) -> str | None:
    """Tell why the history of an adopted v1 file is not the requested repository's (rename redirects are followed).

    A v1 file stores no repository ID, so a repository deleted and recreated under the same name can only be told
    apart by its creation date. The first run of a new repository records the week completed before that run, which
    may have ended up to a week before the creation date; a repository created later than that cannot own the
    history. A recreation within that week or earlier stays undetectable.

    Returns:
        ``None`` when the history is the requested repository's, else the problem a ``reset`` may discard.

    Raises:
        UnreadablePriorFileError: If the stored name does not exist, so nothing proves it is another series.
        MetricsError: If the lookup fails for any other reason; a later run can succeed.
    """
    if prior.repository.lower() != repo.full_name.lower():
        try:
            stored = lookup(prior.repository)
        except HttpStatusError as error:
            if error.code not in {404, 410}:
                raise
            msg = f"the stored repository name does not resolve (HTTP {error.code})"
            raise UnreadablePriorFileError(msg) from error
        if stored.id != repo.id:
            return "the stored repository name belongs to a different repository"
    if repo.created_at and prior.history and (repo.created_at - prior.history[0].end).days > 7:
        return (
            f"the repository was created on {repo.created_at.isoformat()}, more than a week after the first stored "
            f"period ended ({prior.history[0].end.isoformat()})"
        )
    return None


def resolve_identity(
    prior: State | None, repo: RepositoryInfo, options: Options, lookup: Callable[[str], RepositoryInfo], report: Report
) -> tuple[State, bool]:
    """Decide which history carries on: keep it, adopt a v1 file, or refuse a conflicting change.

    Returns:
        The base state (schema 2, requested frequency and package) and whether a v1 file was adopted.

    Raises:
        MetricsError: On a conflicting change without ``reset``.
        UnreadablePriorFileError: If a v1 file's stored repository name cannot be resolved at all.
    """
    fresh = State(2, options.frequency, repo.id, repo.full_name, options.package, None, ())
    if prior is None:
        return fresh, False
    adopted = prior.schema == 1
    problems: list[str] = []
    if adopted:
        mismatch = _v1_repository_problem(prior, repo, lookup)
        if mismatch is not None:
            problems.append(mismatch)
        since = prior.history[0].start if prior.history else None
        current = replace(prior, schema=2, repository_id=repo.id, repository=repo.full_name, package_since=since)
    else:
        if prior.repository_id != repo.id:
            problems.append("the repository is a different one (other numeric ID)")
        current = replace(prior, repository=repo.full_name)
    if current.frequency is not options.frequency:
        problems.append(f"frequency changed from {current.frequency.value} to {options.frequency.value}")
    if current.package != options.package and any(r.downloads is not None for r in current.history):
        problems.append("package changed while recorded periods have downloads")
    if problems:
        if not options.reset:
            msg = (
                f"the existing file is a different series: {'; '.join(problems)}. Write the new series to a new "
                "`output` path (the old file stays untouched); `reset: true` discards the old history as a last resort"
            )
            raise MetricsError(msg)
        report.warn(f"reset discarded the history ({'; '.join(problems)})")
        return fresh, False
    if options.reset:
        report.warn(
            "reset ignored: the stored series matches the inputs, history kept; reset acts only on a conflicting "
            "series, so remove `reset` from a scheduled workflow"
        )
    if current.package != options.package:
        current = replace(current, package=options.package, package_since=None)
    return current, adopted


def _bounded(total: int | None, report: Report) -> int | None:
    """Drop a recomputed total that the reader would refuse."""
    if total is not None and total > MAX_NUMBER:
        report.warn("a recomputed downloads total is above the supported bound and was not stored")
        return None
    return total


def refresh_downloads(
    records: Sequence[Record], since: date | None, daily: DailyDownloads | None, report: Report
) -> list[Record]:
    """Recompute the downloads of every retained period the response covers and that starts on or after ``since``.

    A period the response cannot prove completely keeps its recorded value; periods before ``since`` stay ``None``.
    """
    if daily is None or since is None:
        return list(records)
    refreshed = []
    for record in records:
        if record.start >= since:
            total = _bounded(daily.total(record.start, record.end), report)
            if total is not None:
                record = replace(record, downloads=total)
        refreshed.append(record)
    return refreshed


def record_period(
    base: State,
    repo: RepositoryInfo,
    period: tuple[date, date],
    readings: tuple[int | None, DailyDownloads | None],
    limit: int,
    adopted: bool,
    report: Report,
) -> State:
    """Record the latest completed period (or refresh it when already recorded) and apply retention.

    Args:
        base: State from ``resolve_identity``.
        repo: Repository reading of this run.
        period: Inclusive start and end of the period.
        readings: Used by (``None`` when unread) and the daily downloads (``None`` when unavailable).
        limit: Retained-history limit.
        adopted: Whether this run adopts a v1 file (it keeps every period).
        report: Warning collector.

    Returns:
        The new validated state.
    """
    (start, end), (used_by, daily) = period, readings
    history = list(base.history)
    if history and start < history[-1].start:
        msg = f"period {start.isoformat()} is older than the latest recorded {history[-1].start.isoformat()}"
        raise MetricsError(msg)
    since = base.package_since if base.package_since or not base.package else start
    appended = not history or history[-1].start != start
    if appended:
        gap_free = bool(history) and start == history[-1].end + timedelta(days=1)
        new_stars = repo.stars - history[-1].stars if gap_free else None
        history.append(Record(start, end, repo.stars, new_stars, None, used_by))
    elif used_by is not None:
        history[-1] = replace(history[-1], used_by=used_by)
    history = refresh_downloads(history, since, daily, report)
    if appended and not adopted and len(history) > limit:
        report.notes.append(f"retention dropped {len(history) - limit} older period(s) (history-limit {limit})")
        history = history[-limit:]
    state = replace(base, package_since=since, history=tuple(history))
    validate_state(state)
    return state


def _soft_read[T](label: str, report: Report, read: Callable[[], T]) -> T | None:
    """Read one optional metric; any failure is a warning, never a failed run."""
    try:
        return read()
    except MetricsError as error:
        report.warn(f"{label} unavailable: {error}")
        return None


def update_state(prior: State | None, options: Options, endpoints: Endpoints, report: Report) -> State:
    """Fetch the three metrics and record the latest completed period on top of the prior state."""
    if options.repository is None:
        msg = "repository is required to fetch the metrics"
        raise MetricsError(msg)
    requester = Requester(direct=endpoints.overridden)
    repo = fetch_repository(requester, endpoints, options.repository, options.token)

    def lookup(name: str) -> RepositoryInfo:
        return fetch_repository(requester, endpoints, name, options.token)

    today = options.today or datetime.now(UTC).date()
    period = completed_period(today, options.frequency)
    base, adopted = resolve_identity(prior, repo, options, lookup, report)
    package = base.package
    readings = (
        _soft_read("Used by", report, lambda: fetch_used_by(requester, endpoints, repo.full_name)),
        _soft_read("downloads", report, lambda: fetch_daily_downloads(requester, endpoints, package))
        if package
        else None,
    )
    limit = options.effective_history_limit(options.frequency)
    state = record_period(base, repo, period, readings, limit, adopted, report)
    _warn_missing_downloads(state, readings[1], report)
    return state


def _warn_missing_downloads(state: State, daily: DailyDownloads | None, report: Report) -> None:
    """Warn, naming the cause, when a package is set and the recorded period has no downloads."""
    latest = state.history[-1]
    if not state.package or latest.downloads is not None:
        return
    cause = "PyPI Stats could not be read" if daily is None else daily.missing_reason(latest.start, latest.end)
    report.warn(f"package is set but the downloads of the recorded period stay null: {cause}")


def _count(value: int | None) -> str:
    """Format a count with thousands grouping, or a dash when it was not read (as the SVG does)."""
    return "—" if value is None else f"{value:,}"


def summary_lines(state: State, report: Report, changed: bool, *, render_only: bool) -> list[str]:
    """Build the step summary text."""
    latest = state.history[-1] if state.history else None
    lines = ["### Repo stats", ""]
    mode = "re-rendered from stored history" if render_only else "recorded"
    if latest is None:
        lines.append(f"- `{state.repository}`: no completed {state.frequency.value} recorded yet")
    else:
        lines.append(f"- `{state.repository}`: {mode}, {state.frequency.value} ending {latest.end.isoformat()}")
        stars, downloads, used_by = (_count(v) for v in (latest.stars, latest.downloads, latest.used_by))
        lines.append(f"- stars {stars}, downloads {downloads}, used by {used_by}")
    lines.append(f"- file changed: {str(changed).lower()}")
    lines += [f"- note: {note}" for note in report.notes]
    lines += [f"- warning: {warning}" for warning in report.warnings]
    return lines


def _check_readable_size(state: State, text: str) -> None:
    """Refuse a file the next run could not read back, before the existing file is touched."""
    size, cap = len(text.encode()), max_state_bytes(state.schema)
    if size > cap:
        msg = (
            f"the rendered file would be {size:,} bytes, above the {cap:,}-byte reader cap of a schema "
            f"{state.schema} file; the existing file stays untouched (a run that is not render-only adopts a "
            "schema 1 file into schema 2, which has a higher cap)"
        )
        raise MetricsError(msg)


def _quoted_stars(state: State, options: Options, workspace: Path) -> tuple[Rewrite, ...]:
    """Plan the ``stars-files`` rewrites with the newest recorded star count."""
    if options.stars_text is None:
        return ()
    if not state.history:
        msg = "stars-files needs a recorded period, and the file holds none"
        raise MetricsError(msg)
    return plan_rewrites(options.stars_text, state.history[-1].stars, workspace)


def run(options: Options, endpoints: Endpoints, env: Mapping[str, str]) -> bool:
    """Execute one run and return whether the output file changed.

    Overlapping runs on the same ``output`` are not coordinated here; serialize them with a workflow
    ``concurrency`` group (``cancel-in-progress: false``), the intended mechanism, which arrives in the follow-up
    workflow change.

    Raises:
        MetricsError: On any refusal or failure; the file at ``output`` stays as it was in that case.
    """
    workspace = workspace_root(env)
    target, relative = resolve_output(options.output, workspace)
    prior = read_prior_state(target)
    report = Report()
    if options.render_only:
        if prior is None:
            msg = "render-only needs an existing SVG with stored state at `output`; there is nothing to render"
            raise MetricsError(msg)
        state = prior
    else:
        check_platform(env, endpoints)
        state = update_state(prior, options, endpoints, report)
    periods = options.effective_periods(state.frequency)
    text = render_svg(state, replace(options.presentation, periods=periods))
    rewrites = _quoted_stars(state, options, workspace)  # planned first: a refused file leaves everything as it was
    changed = not unchanged(target, text)
    outputs = {"changed": str(changed).lower(), "path": relative}
    if changed:
        _check_readable_size(state, text)
        # the outputs are written before the file is replaced, so a run that cannot report a change does not make one
        write_atomic(target, text, before_replace=lambda: set_outputs(env, outputs))
    else:
        set_outputs(env, outputs)
    for rewrite in rewrites:
        write_atomic(rewrite.path, rewrite.text)
    if rewrites:
        report.notes.append(f"star counts updated in: {', '.join(f'`{rewrite.name}`' for rewrite in rewrites)}")
    write_summary(env, summary_lines(state, report, changed, render_only=options.render_only))
    return changed


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    """Entry point of the action and of ``python -m repo_stats.metrics``.

    Args:
        argv: Command-line arguments, or ``None`` for ``sys.argv[1:]``.
        env: Environment; ``os.environ`` when omitted.

    Returns:
        Zero on success or ``--help``, one on any refusal or failure (the action's step then fails).
    """
    env = os.environ if env is None else env
    try:
        options = parse_options(argv, env)
        run(options, resolve_endpoints(env), env)
    except MetricsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except SystemExit as error:  # argparse exits by itself: 0 after --help, 2 on a bad argument
        return 1 if error.code else 0
    except Exception as error:  # only the type is printed: a message or traceback may carry a path or a token
        print(f"error: unexpected failure ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0
