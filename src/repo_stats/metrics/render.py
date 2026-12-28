"""SVG drawing: a pure function of the stored state and the presentation options (nothing is fetched here)."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from unicodedata import normalize

from repo_stats.metrics.common import NAMED_COLORS, Metric, Theme
from repo_stats.metrics.state import Record, State, state_element

DEFAULT_COLORS = {Metric.STARS: "#b8860b", Metric.USED_BY: "#8315f9", Metric.DOWNLOADS: "#2a78d6"}
NEGATIVE_COLOR = "#e85d75"
PLOT_LEFT, PLOT_TOP, PLOT_WIDTH, PLOT_HEIGHT = 100.0, 240.0, 1000.0, 290.0
PLOT_BOTTOM = PLOT_TOP + PLOT_HEIGHT
PLOT_RIGHT = PLOT_LEFT + PLOT_WIDTH
FONT = "DejaVu Sans, Arial, sans-serif"
_LABEL_CHAR_PX, _LABEL_GAP_PX = (
    6.5,
    6.0,
)  # generous per-character width of a 12 px label and the gap kept between labels
_CAPTION_CHAR_PX, _CAPTION_GAP_PX = 10.5, 20.0  # generous width of a 14 px bold capital and the gap between captions
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_PALETTES = {
    "light": {
        "bg": "#ffffff",
        "tx": "#0b0b0b",
        "mu": "#6b6a66",
        "cd": "#f6f5f0",
        "gr": "#e1e0d9",
        "ax": "#c3c2b7",
        "lg": "#52514e",
        "em": "#898781",
    },
    "dark": {
        "bg": "#0d1117",
        "tx": "#f0f6fc",
        "mu": "#9198a1",
        "cd": "#161b22",
        "gr": "#30363d",
        "ax": "#484f58",
        "lg": "#c9d1d9",
        "em": "#7d8590",
    },
}


@dataclass(frozen=True)
class Presentation:
    """Presentation inputs; never stored in the state, so changing them never needs a refetch."""

    title: str | None = None
    show: tuple[Metric, ...] = tuple(Metric)
    stars_color: str = DEFAULT_COLORS[Metric.STARS]
    used_by_color: str = DEFAULT_COLORS[Metric.USED_BY]
    downloads_color: str = DEFAULT_COLORS[Metric.DOWNLOADS]
    background: str | None = None
    theme: Theme = Theme.LIGHT
    periods: int = 12


def format_count(value: int) -> str:
    """Shorten a count for drawing with ``k``, ``M``, ``B`` and ``T``; digits are cut, never rounded up.

    Examples:
        >>> [format_count(n) for n in (209, 999, 1_000, 10_135, 99_960, 114_513, 999_600, 2_400_000)]
        ['209', '999', '1k', '10.1k', '99.9k', '114k', '999k', '2.4M']
        >>> [format_count(n) for n in (3_250_000_000, 10**15)]
        ['3.2B', '1000T']
    """
    if value < 1_000:
        return f"{value:,}"
    if value < 100_000:
        return f"{value // 100 / 10:.1f}".removesuffix(".0") + "k"
    if value < 1_000_000:
        return f"{value // 1_000}k"
    unit, suffix = next(pair for pair in ((10**12, "T"), (10**9, "B"), (10**6, "M")) if value >= pair[0])
    return f"{value // (unit // 10) / 10:.1f}".removesuffix(".0") + suffix


def _follows(previous: Record, record: Record) -> bool:
    """Tell whether ``record`` starts the day after ``previous`` ended, i.e. no period was skipped between them."""
    return record.start == previous.end + timedelta(days=1)


def used_by_changes(history: Sequence[Record]) -> list[int | None]:
    """Derive the change of Used by between directly consecutive periods that both carry a reading.

    Examples:
        >>> a = Record(date(2026, 11, 9), date(2026, 11, 15), 10, None, 5, 200)
        >>> b = Record(date(2026, 11, 16), date(2026, 11, 22), 12, 2, 6, 209)
        >>> used_by_changes([a, b])
        [None, 9]
    """
    changes: list[int | None] = []
    for index, record in enumerate(history):
        previous = history[index - 1] if index else None
        known = (
            previous is not None
            and previous.used_by is not None
            and record.used_by is not None
            and _follows(previous, record)
        )
        changes.append(record.used_by - previous.used_by if known else None)  # type: ignore[union-attr, operator]
    return changes


def _day(value: date) -> str:
    """Format a day as ``Nov 9``."""
    return f"{_MONTHS[value.month - 1]} {value.day}"


def _period_range(record: Record) -> str:
    """Format the range of a period, with the year of its end."""
    if record.start == record.end:
        return f"{_day(record.end)}, {record.end.year}"
    return f"{_day(record.start)}–{_day(record.end)}, {record.end.year}"


def _tick_label(record: Record, state: State) -> str:
    """Format the axis label of a period: its end day, or the month and year for a month."""
    if state.frequency.value == "month":
        return f"{_MONTHS[record.end.month - 1]} {record.end.year}"
    return _day(record.end)


def _description(state: State, latest: Record | None) -> str:
    """Build the accessible description with the exact counts of the latest period."""
    period = state.frequency.value
    if latest is None:
        return f"{state.repository}: no completed {period} recorded yet."
    parts = [f"{latest.stars:,} GitHub stars in total"]
    if latest.new_stars is not None:
        parts[0] += f" ({latest.new_stars:+,} new)"
    parts.append("PyPI downloads unknown" if latest.downloads is None else f"{latest.downloads:,} PyPI downloads")
    parts.append("dependents unknown" if latest.used_by is None else f"{latest.used_by:,} dependent repositories")
    return f"{state.repository}, {period} ending {latest.end.isoformat()}: " + ", ".join(parts) + "."


def _luminance(color: str) -> float:
    """Return the WCAG relative luminance of an opaque color name or ``#rgb`` / ``#rrggbb`` value.

    Examples:
        >>> _luminance("white"), _luminance("#000")
        (1.0, 0.0)
    """
    digits = NAMED_COLORS.get(color, color).removeprefix("#")
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    shares = (int(digits[i : i + 2], 16) / 255 for i in (0, 2, 4))
    red, green, blue = (s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4 for s in shares)
    return round(0.2126 * red + 0.7152 * green + 0.0722 * blue, 6)


def _palette_on(background: str) -> dict[str, str]:
    """Build the palette for a custom background: all text in black or white, whichever contrasts more.

    One of the two always reaches a contrast of 4.5:1. Cards and gridlines come from the theme of the same tone.
    """
    shade = _luminance(background) + 0.05
    on_dark = 1.05 / shade >= shade / 0.05
    text = "#ffffff" if on_dark else "#000000"
    base = _PALETTES["dark" if on_dark else "light"]
    return {**base, "bg": background, **dict.fromkeys(("tx", "mu", "lg", "em"), text)}


def _style(view: Presentation) -> list[str]:
    """Return the ``<style>`` block for the theme (``auto`` follows ``prefers-color-scheme``).

    An opaque ``background`` replaces the theme: the text colors then follow the background.
    """

    def rules(palette: dict[str, str]) -> str:
        fills = "".join(f".{k}{{fill:{palette[k]}}}" for k in ("bg", "tx", "mu", "cd", "lg", "em"))
        return fills + f".gr{{stroke:{palette['gr']}}}.ax{{stroke:{palette['ax']}}}.ring{{stroke:{palette['bg']}}}"

    if view.background and view.background != "transparent":
        return [f"  <style>{rules(_palette_on(view.background))}</style>"]
    css = rules(_PALETTES["dark" if view.theme is Theme.DARK else "light"])
    if view.theme is Theme.AUTO:
        css += f"@media (prefers-color-scheme: dark){{{rules(_PALETTES['dark'])}}}"
    if view.background:
        css += f".bg{{fill:{view.background}}}.ring{{stroke:{view.background}}}"
    return [f"  <style>{css}</style>"]


def _cards(items: Sequence[tuple[str, str, str]]) -> list[str]:
    """Draw a row of metric cards; widths follow the text length.

    The text uses the themed colors, which stay readable in both themes; the metric color is a swatch by the label.
    """
    row_left, row_width, gap = 56.0, 1088.0, 18.0
    needs = [max(len(label) * 9.0 + 18.0, len(value) * 19.0) + 40.0 for label, value, _ in items]
    scale = (row_width - gap * (len(items) - 1)) / sum(needs)
    lines: list[str] = []
    x = row_left
    for (label, value, color), need in zip(items, needs, strict=True):
        width = need * scale
        lines += [
            f'    <rect class="cd" x="{x:.1f}" y="112" width="{width:.1f}" height="82" rx="10"/>',
            f'    <rect x="{x + 20:.1f}" y="131" width="12" height="10" rx="2" fill="{color}"/>',
            f'    <text class="mu" x="{x + 38:.1f}" y="141" font-size="14">{escape(label)}</text>',
            f'    <text class="tx" x="{x + width / 2:.1f}" y="176" text-anchor="middle" font-size="28" '
            f'font-weight="700">{escape(value)}</text>',
        ]
        x += width + gap
    return lines


def _glyph_width_em(char: str) -> float:
    """Estimate the width of one bold glyph in em; a script other than Latin is taken as wide."""
    base = normalize("NFD", char)[0]  # an accented letter is as wide as the letter under the accent
    return 1.1 if not base.isascii() or base.isupper() or base in "mw@%&#+=<>~^" else 0.65


def _title_size(title: str) -> float:
    """Pick the font size that keeps the bold title inside the image, without distorting its glyphs.

    The font of the viewer decides the real width, so the estimate keeps a margin of 15 percent. A script with much
    wider glyphs than that may still pass the right edge.

    Examples:
        >>> _title_size("widget weekly growth"), round(_title_size("W" * 80), 1)
        (30.0, 10.8)
    """
    return min(30.0, 1088.0 / (1.15 * sum(map(_glyph_width_em, title))))


def _header(state: State, view: Presentation, latest: Record | None) -> list[str]:
    """Draw the document opening: title, state element, background, heading and the cards."""
    title = view.title or f"{state.repository} {state.frequency.adjective} growth"
    period = state.frequency.value
    subtitle = (
        f"Awaiting first completed {period}"
        if latest is None
        else f"Latest completed {period} · {_period_range(latest)}"
    )
    cards = []
    colors = {
        Metric.STARS: view.stars_color,
        Metric.USED_BY: view.used_by_color,
        Metric.DOWNLOADS: view.downloads_color,
    }
    values = {
        Metric.STARS: ("GITHUB STARS", "—" if latest is None else format_count(latest.stars)),
        Metric.DOWNLOADS: (
            "PYPI · EXCLUDING MIRRORS",
            "—"
            if latest is None or latest.downloads is None
            else f"{format_count(latest.downloads)} {state.frequency.adjective} downloads",
        ),
        Metric.USED_BY: (
            "USED BY",
            "—" if latest is None or latest.used_by is None else f"{format_count(latest.used_by)} repos",
        ),
    }
    for metric in (Metric.STARS, Metric.DOWNLOADS, Metric.USED_BY):
        if metric in view.show:
            cards.append((*values[metric], colors[metric]))
    return [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="640" viewBox="0 0 1200 640" '
        'role="img" aria-labelledby="title description">',
        f'  <title id="title">{escape(title)}</title>',
        f'  <desc id="description">{escape(_description(state, latest))}</desc>',
        f"  {state_element(state)}",
        *_style(view),
        '  <rect class="bg" width="1200" height="640" rx="18"/>',
        f'  <text class="tx" x="56" y="58" font-family="{FONT}" font-size="{_title_size(title):.1f}" font-weight="700">'
        f"{escape(title)}</text>",
        f'  <text class="mu" x="56" y="86" font-family="{FONT}" font-size="15">{escape(subtitle)}</text>',
        f'  <g font-family="{FONT}">',
        *(_cards(cards) if cards else []),
        "  </g>",
    ]


@dataclass(frozen=True)
class _Scale:
    """Value ranges of the two axes."""

    bar_min: int
    bar_max: int
    line_max: int

    def bar_y(self, value: int) -> float:
        """Map a bar value to a vertical position."""
        return PLOT_BOTTOM - ((value - self.bar_min) / (self.bar_max - self.bar_min)) * PLOT_HEIGHT

    def line_y(self, value: int) -> float:
        """Map a downloads value to a vertical position."""
        return PLOT_BOTTOM - (value / self.line_max) * PLOT_HEIGHT


def _axis_range(low: int, high: int) -> tuple[int, int]:
    """Widen ``low``..``high`` (zero included) so that no label of the three gridlines has to cut a digit.

    The bottom, middle and top values are whole multiples of one power of ten and below a hundred of it, so each has
    at most two significant digits, which ``format_count`` always shows.

    Examples:
        >>> _axis_range(0, 1198), _axis_range(-5, 1198), _axis_range(0, 3)
        ((0, 1200), (-100, 1300), (0, 4))
    """
    unit = 10 ** max(len(str(max(-low, high))) - 2, 0)
    while True:
        bottom = low // unit * unit
        step = max(-((bottom - high) // (2 * unit)), 1) * unit  # half the span, rounded up to the unit
        top = bottom + 2 * step
        if max(-bottom, top) < 100 * unit:
            return bottom, top
        unit *= 10


def _scale(display: Sequence[Record], changes: Sequence[int | None], view: Presentation) -> _Scale:
    """Compute the axis ranges from the drawn values only."""
    values = [r.new_stars for r in display if Metric.STARS in view.show and r.new_stars is not None]
    values += [c for c in changes if Metric.USED_BY in view.show and c is not None]
    bar_min, bar_max = _axis_range(min([0, *values]), max([0, *values]))
    downloads = [r.downloads for r in display if r.downloads is not None]
    _, line_max = _axis_range(0, max([0, *downloads]))
    return _Scale(bar_min, bar_max, line_max)


def _axes(scale: _Scale, view: Presentation, adjective: str) -> list[str]:
    """Draw gridlines, frame, tick labels and axis captions for the drawn metrics."""
    left = Metric.STARS in view.show or Metric.USED_BY in view.show
    right = Metric.DOWNLOADS in view.show
    lines = ['  <g aria-hidden="true" fill="none" stroke-width="1">']
    lines += [
        f'    <path class="gr" d="M{PLOT_LEFT:.0f} {PLOT_BOTTOM - s / 2 * PLOT_HEIGHT:.1f}H{PLOT_RIGHT:.0f}"/>'
        for s in range(3)
    ]
    lines += [
        "  </g>",
        f'  <path class="ax" d="M{PLOT_LEFT:.0f} {PLOT_TOP:.0f}V{PLOT_BOTTOM:.0f}H{PLOT_LEFT + PLOT_WIDTH:.0f}" '
        'fill="none" stroke-width="1.5"/>',
        f'  <g class="mu" font-family="{FONT}" font-size="13">',
    ]
    for step in range(3):
        fraction, y = step / 2, PLOT_BOTTOM - step / 2 * PLOT_HEIGHT
        if left:
            tick = round(scale.bar_min + fraction * (scale.bar_max - scale.bar_min))
            sign = "-" if tick < 0 else "+"
            lines.append(f'    <text x="88" y="{y + 5:.1f}" text-anchor="end">{sign}{format_count(abs(tick))}</text>')
        if right:
            lines.append(
                f'    <text x="1112" y="{y + 5:.1f}" text-anchor="start">'
                f"{format_count(round(fraction * scale.line_max))}</text>"
            )
    x = PLOT_LEFT
    for metric, text, color in (
        (Metric.STARS, "NEW STARS", view.stars_color),
        (Metric.USED_BY, "NEW USED BY", view.used_by_color),
    ):
        if metric in view.show:
            lines += [
                f'    <rect x="{x:.1f}" y="211" width="12" height="10" rx="2" fill="{color}"/>',
                f'    <text class="lg" x="{x + 18:.1f}" y="221" font-size="14" font-weight="700">{text}</text>',
            ]
            x += 18 + len(text) * _CAPTION_CHAR_PX + _CAPTION_GAP_PX
    if right:
        lines += [
            f'    <text class="lg" x="1086" y="221" font-size="14" font-weight="700" text-anchor="end">'
            f"{adjective.upper()} DOWNLOADS</text>",
            f'    <rect x="{PLOT_RIGHT - 12:.1f}" y="211" width="12" height="10" rx="2" '
            f'fill="{view.downloads_color}"/>',
        ]
    lines.append("  </g>")
    return lines


def _bars_and_line(
    display: Sequence[Record], changes: Sequence[int | None], scale: _Scale, view: Presentation
) -> list[str]:
    """Draw the star and Used by bars and the downloads line."""
    spacing = PLOT_WIDTH / len(display)
    both = Metric.STARS in view.show and Metric.USED_BY in view.show and any(c is not None for c in changes)
    width = min(22.0, spacing * 0.25) if both else min(44.0, spacing * 0.5)
    zero_y = scale.bar_y(0)

    def bar(center: float, value: int, color: str) -> str:
        height = max(abs(zero_y - scale.bar_y(value)), 1.0)
        top = zero_y if value < 0 else zero_y - height  # even the thinnest bar stays on the side of its sign
        return (
            f'    <rect x="{center - width / 2:.1f}" y="{top:.1f}" width="{width:.1f}" '
            f'height="{height:.1f}" rx="4" fill="{color}"/>'
        )

    bars: list[str] = ['  <g id="bars">']
    segments: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for index, record in enumerate(display):
        if index and current and not _follows(display[index - 1], record):
            segments, current = [*segments, current], []  # a skipped period must not be bridged by the line
        x = PLOT_LEFT + (index + 0.5) * spacing
        if Metric.STARS in view.show and record.new_stars is not None:
            bars.append(
                bar(
                    x - width / 2 - 1 if both else x,
                    record.new_stars,
                    view.stars_color if record.new_stars >= 0 else NEGATIVE_COLOR,
                )
            )
        change = changes[index]
        if Metric.USED_BY in view.show and change is not None:
            bars.append(
                bar(x + width / 2 + 1 if both else x, change, view.used_by_color if change >= 0 else NEGATIVE_COLOR)
            )
        if Metric.DOWNLOADS in view.show and record.downloads is not None:
            current.append((x, scale.line_y(record.downloads)))
        elif current:
            segments, current = [*segments, current], []
    segments = [*segments, current] if current else segments
    lines = [*bars, "  </g>", '  <g id="downloads">']
    for points in segments:
        if len(points) > 1:
            joined = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
            lines.append(
                f'    <polyline points="{joined}" fill="none" stroke="{view.downloads_color}" stroke-width="4" '
                'stroke-linecap="round" stroke-linejoin="round"/>'
            )
        lines += [
            f'    <circle class="ring" cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{view.downloads_color}" stroke-width="2"/>'
            for x, y in points
        ]
    return [*lines, "  </g>"]


def _label_stride(labels: Sequence[str], spacing: float) -> int:
    """Count how many periods one label must span so neighbouring labels do not overlap.

    Examples:
        >>> _label_stride(["Nov 9", "Nov 16"], 83.3)
        1
        >>> _label_stride(["Nov 18"] * 200, 5.0)
        9
    """
    width = max((len(label) for label in labels), default=0) * _LABEL_CHAR_PX + _LABEL_GAP_PX
    return max(1, math.ceil(width / spacing))


def _labels(display: Sequence[Record], state: State) -> list[str]:
    """Draw the period labels under the plot, thinned out when the periods are too narrow; the latest is kept."""
    spacing = PLOT_WIDTH / len(display)
    texts = [_tick_label(record, state) for record in display]
    stride = _label_stride(texts, spacing)
    lines = [f'  <g class="mu" font-family="{FONT}" font-size="12" text-anchor="middle">']
    for index, text in enumerate(texts):
        if (len(texts) - 1 - index) % stride == 0:
            lines.append(f'    <text x="{PLOT_LEFT + (index + 0.5) * spacing:.1f}" y="552">{text}</text>')
    return [*lines, "  </g>"]


def _legend(view: Presentation, adjective: str) -> list[str]:
    """Draw the legend of the drawn metrics, centered."""
    items = []
    if Metric.STARS in view.show:
        items.append(
            (
                150,
                f'<rect x="{{x}}" y="593" width="18" height="12" rx="2" fill="{view.stars_color}"/>',
                28,
                "New GitHub stars",
            )
        )
    if Metric.USED_BY in view.show:
        items.append(
            (
                160,
                f'<rect x="{{x}}" y="593" width="18" height="12" rx="2" fill="{view.used_by_color}"/>',
                28,
                "New used-by repos",
            )
        )
    if Metric.DOWNLOADS in view.show:
        mark = (
            f'<path d="M{{x}} 599h28" fill="none" stroke="{view.downloads_color}" stroke-width="4" '
            'stroke-linecap="round"/>'
            f'<circle cx="{{c}}" cy="599" r="4" fill="{view.downloads_color}"/>'
        )
        items.append((160, mark, 38, f"PyPI downloads ({adjective})"))
    x = 600 - sum(item[0] for item in items) / 2
    lines = [f'  <g class="lg" font-family="{FONT}" font-size="13">']
    for advance, mark, offset, text in items:
        lines.append(f"    {mark.format(x=f'{x:.0f}', c=f'{x + 14:.0f}')}")
        lines.append(f'    <text x="{x + offset:.0f}" y="604">{escape(text)}</text>')
        x += advance
    return [*lines, "  </g>"]


def render_svg(state: State, view: Presentation) -> str:
    """Render the state as one self-contained, deterministic SVG document.

    Every text value is escaped, every color comes from the validated allowlist and the state is embedded in the
    ``<metadata>`` element, so the file is both the picture and the database.

    Args:
        state: Validated state to draw and embed.
        view: Presentation options.

    Returns:
        The complete SVG text.
    """
    display = state.history[-view.periods :]
    changes = used_by_changes(state.history)[len(state.history) - len(display) :]
    latest = display[-1] if display else None
    lines = _header(state, view, latest)
    adjective = state.frequency.adjective
    if display:
        scale = _scale(display, changes, view)
        lines += _axes(scale, view, adjective)
        lines += _bars_and_line(display, changes, scale, view)
        lines += _labels(display, state)
    else:
        lines += _axes(_scale([], [], view), view, adjective)
        lines.append(
            f'  <text class="em" x="600" y="395" font-family="{FONT}" font-size="18" text-anchor="middle">'
            "Metrics will appear after the first scheduled update.</text>"
        )
    lines += [*_legend(view, adjective), "</svg>"]
    return "\n".join(lines) + "\n"
