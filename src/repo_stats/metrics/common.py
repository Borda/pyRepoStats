"""Shared constants, closed option sets and validators of the metrics generator (standard library only)."""

import re
from enum import StrEnum

#: Largest absolute value any stored number may have; the reader rejects more and the writer never writes more.
MAX_NUMBER = 10**15
#: Color names the inputs accept besides hex values, with the value CSS gives each.
NAMED_COLORS = {
    "black": "#000000",
    "white": "#ffffff",
    "gray": "#808080",
    "grey": "#808080",
    "silver": "#c0c0c0",
    "red": "#ff0000",
    "crimson": "#dc143c",
    "orange": "#ffa500",
    "gold": "#ffd700",
    "goldenrod": "#daa520",
    "yellow": "#ffff00",
    "green": "#008000",
    "teal": "#008080",
    "cyan": "#00ffff",
    "blue": "#0000ff",
    "navy": "#000080",
    "purple": "#800080",
    "magenta": "#ff00ff",
    "pink": "#ffc0cb",
    "brown": "#a52a2a",
}


class MetricsError(RuntimeError):
    """Raised when metrics cannot be fetched, validated, stored or rendered."""


class Frequency(StrEnum):
    """Size of one recorded period."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"

    @property
    def adjective(self) -> str:
        """Return the adjective used in drawn labels.

        Examples:
            >>> Frequency.WEEK.adjective
            'weekly'
        """
        return {"day": "daily", "week": "weekly", "month": "monthly"}[self.value]


class Metric(StrEnum):
    """One of the three collected metrics."""

    STARS = "stars"
    USED_BY = "used_by"
    DOWNLOADS = "downloads"


class Theme(StrEnum):
    """Color theme of the drawing."""

    LIGHT = "light"
    DARK = "dark"
    AUTO = "auto"


#: Displayed window per frequency.
DEFAULT_WINDOW = {Frequency.DAY: 30, Frequency.WEEK: 12, Frequency.MONTH: 12}
#: Retained history per frequency.
DEFAULT_HISTORY = {Frequency.DAY: 366, Frequency.WEEK: 104, Frequency.MONTH: 60}
HISTORY_LIMIT_BOUNDS = (1, 2000)
PERIODS_BOUNDS = (1, 200)

# C0 and C1 controls (newline included) and code points XML 1.0 cannot represent.
_FORBIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff￾￿]")
_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
_PACKAGE = re.compile(r"[A-Za-z0-9]|[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]")


def has_forbidden_char(text: str) -> bool:
    """Tell whether ``text`` holds a control character or a code point XML 1.0 cannot represent.

    Examples:
        >>> has_forbidden_char("a\\nb"), has_forbidden_char("plain ünï")
        (True, False)
    """
    return _FORBIDDEN.search(text) is not None


def check_repository(value: str) -> str:
    """Validate an ``owner/name`` repository identifier.

    Args:
        value: Candidate identifier.

    Returns:
        The unchanged identifier.

    Raises:
        MetricsError: If it is not two non-empty segments of ``A-Za-z0-9_.-`` or a segment is ``.`` or ``..``.

    Examples:
        >>> check_repository("Borda/pyRepoStats")
        'Borda/pyRepoStats'
        >>> check_repository("owner/..")
        Traceback (most recent call last):
        ...
        repo_stats.metrics.common.MetricsError: repository must be owner/name using A-Za-z0-9_.- (no . or .. segment)
    """
    parts = value.split("/") if isinstance(value, str) else []
    if len(parts) != 2 or not all(_SEGMENT.fullmatch(part) and part not in {".", ".."} for part in parts):
        msg = "repository must be owner/name using A-Za-z0-9_.- (no . or .. segment)"
        raise MetricsError(msg)
    return value


def normalize_package(value: str) -> str:
    """Validate a PyPI package name and return it in its PEP 503 normalized form.

    Examples:
        >>> normalize_package("My_Pkg.name")
        'my-pkg-name'
    """
    if not isinstance(value, str) or len(value) > 200 or not _PACKAGE.fullmatch(value):
        msg = "package must be a valid PyPI project name"
        raise MetricsError(msg)
    return re.sub(r"[-_.]+", "-", value).lower()


def check_number(value: object, name: str, *, signed: bool = False) -> int:
    """Validate one stored or fetched count.

    Args:
        value: Candidate value.
        name: Field name for error messages.
        signed: Whether a negative value (a delta) is allowed.

    Returns:
        The value as a validated integer within ``MAX_NUMBER``.

    Raises:
        MetricsError: If it is not an integer (a boolean is not), negative where unsigned, or above the bound.

    Examples:
        >>> check_number(5, "stars")
        5
        >>> check_number(10**15 + 1, "stars")
        Traceback (most recent call last):
        ...
        repo_stats.metrics.common.MetricsError: stars must be an integer between 0 and 1000000000000000
    """
    if isinstance(value, bool) or not isinstance(value, int) or abs(value) > MAX_NUMBER or (value < 0 and not signed):
        low = -MAX_NUMBER if signed else 0
        msg = f"{name} must be an integer between {low} and {MAX_NUMBER}"
        raise MetricsError(msg)
    return value
