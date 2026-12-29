"""Input parsing and validation (contract: inputs and rendering safety).

Every input arrives as a string, from the command line or from ``REPO_STATS_<NAME>`` environment variables that the
action fills from its inputs; an empty string means "not set". Nothing is ever interpolated into shell text.
"""

import argparse
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from repo_stats.metrics.common import (
    DEFAULT_HISTORY,
    DEFAULT_WINDOW,
    HISTORY_LIMIT_BOUNDS,
    NAMED_COLORS,
    PERIODS_BOUNDS,
    Frequency,
    Metric,
    MetricsError,
    Theme,
    check_repository,
    has_forbidden_char,
    normalize_package,
)
from repo_stats.metrics.render import DEFAULT_COLORS, Presentation

ENV_PREFIX = "REPO_STATS_"
#: Test seam: the date a run takes as today, for the action, which has no input for it. Ignored outside test mode.
ENV_TEST_TODAY = "REPO_STATS_TEST_TODAY"
#: Test seam: exactly ``true`` turns the test mode on; never set it in a production run.
ENV_TEST_MODE = "REPO_STATS_TEST_MODE"
DEFAULT_OUTPUT = "assets/repo-stats.svg"
MAX_TITLE_LENGTH = 80
MAX_COLORS_LENGTH = 500
_COLOR_NAMES = frozenset(NAMED_COLORS) | {"transparent"}
_HEX_COLOR = re.compile(r"#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})")
_DIGITS = re.compile(r"[0-9]{1,6}")
_FIELDS = (
    "output",
    "repository",
    "package",
    "frequency",
    "periods",
    "history-limit",
    "title",
    "show",
    "colors",
    "background",
    "theme",
)
_FLAGS = ("render-only", "reset")


@dataclass(frozen=True)
class Options:
    """Validated inputs of one run."""

    output: str
    #: ``None`` only in a render-only run, which reads the repository from the stored file and never fetches it.
    repository: str | None
    package: str | None
    frequency: Frequency
    periods: int | None
    history_limit: int | None
    presentation: Presentation
    token: str | None
    render_only: bool
    reset: bool
    today: date | None

    def effective_history_limit(self, frequency: Frequency) -> int:
        """Return the retained-history limit: the input, or the default of ``frequency``.

        A limit of 1 keeps no earlier period, so a change in Used by cannot be computed; that needs 2 or more.
        """
        return self.history_limit or DEFAULT_HISTORY[frequency]

    def effective_periods(self, frequency: Frequency) -> int:
        """Return the displayed window: the input, or the smaller of its default and the history limit."""
        return self.periods or min(DEFAULT_WINDOW[frequency], self.effective_history_limit(frequency))


def build_parser(env: Mapping[str, str]) -> argparse.ArgumentParser:
    """Build the argument parser; defaults come from the ``REPO_STATS_*`` variables of ``env``."""
    parser = argparse.ArgumentParser(
        prog="python -m repo_stats.metrics",
        allow_abbrev=False,
        description="Record GitHub stars, Used by and PyPI downloads of the latest completed period in one SVG.",
    )
    for name in _FIELDS:
        parser.add_argument(f"--{name}", default=env.get(ENV_PREFIX + name.upper().replace("-", "_"), ""))
    for name in _FLAGS:
        parser.add_argument(
            f"--{name}", nargs="?", const="true", default=env.get(ENV_PREFIX + name.upper().replace("-", "_"), "")
        )
    today = env.get(ENV_TEST_TODAY, "") if env.get(ENV_TEST_MODE) == "true" else ""
    parser.add_argument("--today", default=today, help=argparse.SUPPRESS)
    return parser


def _boolean(value: str, name: str) -> bool:
    """Parse exactly ``true`` or ``false`` (empty means false)."""
    if value in {"", "false"}:
        return False
    if value == "true":
        return True
    msg = f"{name} must be exactly true or false"
    raise MetricsError(msg)


def _integer(value: str, name: str, bounds: tuple[int, int]) -> int | None:
    """Parse a bounded integer; empty means unset."""
    if not value:
        return None
    if not _DIGITS.fullmatch(value) or not bounds[0] <= int(value) <= bounds[1]:
        msg = f"{name} must be an integer from {bounds[0]} to {bounds[1]}"
        raise MetricsError(msg)
    return int(value)


def _color(value: str, name: str, default: str | None) -> str | None:
    """Validate a color against the allowlist (``#rgb``, ``#rrggbb`` or a small named set)."""
    if not value:
        return default
    if _HEX_COLOR.fullmatch(value) or value in _COLOR_NAMES:
        return value
    msg = f"{name} must be #rgb, #rrggbb or one of: {', '.join(sorted(_COLOR_NAMES))}"
    raise MetricsError(msg)


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object, refusing a key that appears twice (the last one would silently win)."""
    keys = [key for key, _ in pairs]
    for key in keys:
        if keys.count(key) > 1:
            msg = f"colors names {key[:40]!r} more than once"
            raise MetricsError(msg)
    return dict(pairs)


def _colors(value: str) -> dict[Metric, str]:
    """Parse the ``colors`` input: a JSON object mapping a series to its color; a series left out keeps its default.

    Examples:
        >>> _colors('{"stars": "red"}')[Metric.STARS]
        'red'
    """
    if len(value) > MAX_COLORS_LENGTH:  # before the blank check, so padding cannot slip past the limit
        msg = f"colors must be at most {MAX_COLORS_LENGTH} characters"
        raise MetricsError(msg)
    colors = dict(DEFAULT_COLORS)
    if not value.strip():
        return colors
    example = '{"stars": "#b8860b", "used_by": "purple"}'
    try:
        chosen = json.loads(value, object_pairs_hook=_no_duplicate_keys)
    except ValueError as error:  # the length limit keeps nesting far below the recursion limit
        msg = f"colors must be a JSON object such as {example} ({error})"
        raise MetricsError(msg) from error
    if not isinstance(chosen, dict):
        msg = f"colors must be a JSON object such as {example}"
        raise MetricsError(msg)
    for key, color in chosen.items():
        try:
            metric = Metric(key)
        except ValueError as error:
            msg = f"colors names the unknown series {key[:40]!r}; use {', '.join(member.value for member in Metric)}"
            raise MetricsError(msg) from error
        if not isinstance(color, str) or not color:
            msg = f"colors.{metric.value} must be a color string"
            raise MetricsError(msg)
        colors[metric] = _color(color, f"colors.{metric.value}", None)
    return colors


def _choice[T: (Frequency, Theme)](kind: type[T], value: str, name: str, default: T) -> T:
    """Parse a member of a closed option set."""
    if not value:
        return default
    try:
        return kind(value)
    except ValueError as error:
        msg = f"{name} must be one of: {', '.join(member.value for member in kind)}"
        raise MetricsError(msg) from error


def _show(value: str) -> tuple[Metric, ...]:
    """Parse the comma-separated subset of metrics to draw; empty means all three."""
    if not value:
        return tuple(Metric)
    try:
        chosen = {Metric(item.strip()) for item in value.split(",")}
    except ValueError as error:
        msg = f"show must be a comma-separated subset of: {', '.join(member.value for member in Metric)}"
        raise MetricsError(msg) from error
    return tuple(metric for metric in Metric if metric in chosen)


def parse_options(argv: Sequence[str] | None, env: Mapping[str, str]) -> Options:
    """Parse and validate every input; each one is format-checked in every mode.

    Args:
        argv: Command-line arguments, or ``None`` for ``sys.argv[1:]``.
        env: Environment (inputs, ``GITHUB_REPOSITORY``, token).

    Returns:
        The validated options.

    Raises:
        MetricsError: On any invalid value, on the combination ``reset`` with ``render-only``, or on a missing
            repository outside a render-only run.
    """
    raw = vars(build_parser(env).parse_args(argv))
    token = env.get(ENV_PREFIX + "TOKEN") or env.get("GITHUB_TOKEN") or ""
    for name, value in (*raw.items(), ("token", token)):
        # the JSON text of colors may span lines; its strings are checked as parsed
        if name != "colors" and has_forbidden_char(value):
            msg = f"{name.replace('_', '-')} holds a control or non-XML character"
            raise MetricsError(msg)
    render_only, reset = _boolean(raw["render_only"], "render-only"), _boolean(raw["reset"], "reset")
    if render_only and reset:
        msg = "reset and render-only cannot be combined: render-only never changes stored history"
        raise MetricsError(msg)
    if len(raw["title"]) > MAX_TITLE_LENGTH:
        msg = f"title must be at most {MAX_TITLE_LENGTH} characters"
        raise MetricsError(msg)
    repository = raw["repository"] or env.get("GITHUB_REPOSITORY", "")
    if not repository and not render_only:
        msg = "repository is required: set the `repository` input or run where GITHUB_REPOSITORY is set"
        raise MetricsError(msg)
    frequency = _choice(Frequency, raw["frequency"], "frequency", Frequency.WEEK)
    colors = _colors(raw["colors"])
    options = Options(
        output=raw["output"] or DEFAULT_OUTPUT,
        repository=check_repository(repository) if repository else None,
        package=normalize_package(raw["package"]) if raw["package"] else None,
        frequency=frequency,
        periods=_integer(raw["periods"], "periods", PERIODS_BOUNDS),
        history_limit=_integer(raw["history_limit"], "history-limit", HISTORY_LIMIT_BOUNDS),
        presentation=Presentation(
            title=raw["title"] or None,
            show=_show(raw["show"]),
            stars_color=colors[Metric.STARS],
            used_by_color=colors[Metric.USED_BY],
            downloads_color=colors[Metric.DOWNLOADS],
            background=_color(raw["background"], "background", None),
            theme=_choice(Theme, raw["theme"], "theme", Theme.LIGHT),
        ),
        token=token or None,
        render_only=render_only,
        reset=reset,
        today=_today(raw["today"]),
    )
    if not render_only and options.periods and options.periods > options.effective_history_limit(frequency):
        msg = (
            f"periods ({options.periods}) is greater than history-limit ({options.effective_history_limit(frequency)})"
        )
        raise MetricsError(msg)
    return options


def _today(value: str) -> date | None:
    """Parse the hidden ``--today YYYY-MM-DD`` option or its test variable; empty means the current UTC date."""
    if not value:
        return None
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError(value)
        today = date.fromisoformat(value)
        if today.year < 1970:  # period arithmetic needs room before the date
            raise ValueError(value)
    except ValueError as error:
        msg = f"--today must be YYYY-MM-DD from 1970 on, got {value!r}"
        raise MetricsError(msg) from error
    return today
