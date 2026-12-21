"""Keep the star counts quoted in other files equal to the recorded one (standard library only).

The caller writes each quoted phrase as a template with one placeholder, such as ``{rounded} GitHub stars``. The
words around the placeholder are matched literally, so no input is ever read as a regular expression.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from repo_stats.metrics.common import MetricsError, has_forbidden_char
from repo_stats.metrics.output import resolve_output

#: A round number is quoted as "nearly N" when the count is at most this far below the next thousand N.
NEARLY_WITHIN = 250
#: An integer with or without thousands separators.
_NUMBER = r"[0-9]+(?:,[0-9]{3})*"
_PLACEHOLDER = re.compile(r"\{(count|rounded|short)\}")


class Style(StrEnum):
    """Form of the count that a placeholder stands for."""

    COUNT = "count"
    ROUNDED = "rounded"
    SHORT = "short"


#: What an already written count of each style looks like.
_WRITTEN = {
    Style.COUNT: _NUMBER,
    Style.ROUNDED: rf"(?:nearly {_NUMBER}|{_NUMBER}\+)",
    Style.SHORT: r"[0-9]+(?:\.[0-9]+)?k?",
}


@dataclass(frozen=True)
class Template:
    """One line of ``stars-text``: the literal words before and after the placeholder."""

    style: Style
    before: str
    after: str

    def pattern(self) -> re.Pattern[str]:
        """Return the expression that matches the count alone, between the literal words."""
        before = f"(?<={re.escape(self.before)})" if self.before else r"(?<![0-9A-Za-z_.,])"
        after = f"(?={re.escape(self.after)})" if self.after else r"(?![0-9A-Za-z_]|[.,][0-9])"
        return re.compile(before + _WRITTEN[self.style] + after)


@dataclass(frozen=True)
class StarsText:
    """The files to rewrite and the phrases to look for in them."""

    files: tuple[str, ...]
    templates: tuple[Template, ...]


class Rewrite(NamedTuple):
    """The new text of one listed file."""

    name: str
    path: Path
    text: str


def _lines(value: str, name: str) -> tuple[str, ...]:
    """Split a multi-line input into its non-blank lines."""
    lines = tuple(line.strip() for line in value.splitlines() if line.strip())
    if any(has_forbidden_char(line) for line in lines):
        msg = f"{name} holds a control or non-XML character"
        raise MetricsError(msg)
    return lines


def _template(line: str) -> Template:
    """Parse one template line."""
    parts = _PLACEHOLDER.split(line)
    if len(parts) != 3:
        msg = f"stars-text needs exactly one of {{count}}, {{rounded}} or {{short}} per line, got {line[:80]!r}"
        raise MetricsError(msg)
    before, style, after = parts
    if not any(char.isalpha() for char in before + after):
        msg = f"stars-text needs words around the placeholder, or it would rewrite every number: {line[:80]!r}"
        raise MetricsError(msg)
    return Template(Style(style), before, after)


def parse_stars_text(files: str, text: str) -> StarsText | None:
    """Parse the ``stars-files`` and ``stars-text`` inputs, one entry per line.

    Returns:
        ``None`` when both are empty.

    Raises:
        MetricsError: If only one is given, or a line is not a usable template.

    Examples:
        >>> parse_stars_text("docs/index.md", "{rounded} GitHub stars").files
        ('docs/index.md',)
        >>> parse_stars_text("", "") is None
        True
    """
    names, lines = _lines(files, "stars-files"), _lines(text, "stars-text")
    if not names and not lines:
        return None
    if not names or not lines:
        msg = "stars-files and stars-text are used together: give both or neither"
        raise MetricsError(msg)
    return StarsText(names, tuple(_template(line) for line in lines))


def format_count(stars: int, style: Style, written: str) -> str:
    """Render ``stars`` in ``style``; an exact count keeps the thousands separators of the ``written`` one.

    Examples:
        >>> format_count(10383, Style.ROUNDED, ""), format_count(10383, Style.SHORT, "")
        ('10,000+', '10.4k')
        >>> format_count(10383, Style.COUNT, "9,999")
        '10,383'
    """
    if style is Style.COUNT:
        return f"{stars:,}" if "," in written else str(stars)
    if style is Style.SHORT:
        return str(stars) if stars < 1000 else f"{stars / 1000:.1f}".removesuffix(".0") + "k"
    following = (stars // 1000 + 1) * 1000
    if following - stars <= NEARLY_WITHIN:
        return f"nearly {following:,}"
    return f"{stars // 1000 * 1000 or stars:,}+"


def _rewrite(text: str, templates: tuple[Template, ...], stars: int) -> tuple[str, int]:
    """Apply every template to ``text``; return the new text and how many counts were found."""
    found = 0
    for template in templates:

        def replace(match: re.Match[str], style: Style = template.style) -> str:
            return format_count(stars, style, match[0])

        text, count = template.pattern().subn(replace, text)
        found += count
    return text, found


def _read(name: str, workspace: Path) -> tuple[Path, str]:
    """Read one listed file under the same path rules as ``output``, keeping its line endings."""
    try:
        path, _ = resolve_output(name, workspace)
        with path.open(encoding="utf-8", newline="") as handle:
            return path, handle.read()
    except MetricsError as error:
        msg = f"stars-files {name!r} refused: {error}"
        raise MetricsError(msg) from error
    except (OSError, UnicodeDecodeError) as error:
        msg = f"stars-files {name} cannot be read ({type(error).__name__})"
        raise MetricsError(msg) from error


def plan_rewrites(request: StarsText, stars: int, workspace: Path) -> tuple[Rewrite, ...]:
    """Work out every change before any file is written.

    Returns:
        One entry for each listed file whose text changes.

    Raises:
        MetricsError: If a file cannot be read, or holds no count that any template finds.
    """
    changes: list[Rewrite] = []
    for name in request.files:
        path, text = _read(name, workspace)
        updated, found = _rewrite(text, request.templates, stars)
        if not found:
            msg = f"stars-files {name} matches no line of stars-text"
            raise MetricsError(msg)
        if updated != text:
            changes.append(Rewrite(name, path, updated))
    return tuple(changes)
