"""Drawing: deterministic output, valid XML for every presentation, no markup from any text value."""

import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

import pytest

from repo_stats.metrics.common import Frequency, Metric, Theme
from repo_stats.metrics.render import Presentation, render_svg
from repo_stats.metrics.state import Record, State, parse_state

GOLDEN = Path(__file__).parent / "golden" / "weekly.svg"


def sample_state(frequency: Frequency = Frequency.WEEK, n: int = 6, *, downloads: bool = True) -> State:
    """Build a deterministic state with growth, one drop in stars and one missing downloads value."""
    records = []
    first = date(2026, 8, 3)
    stars = 1000
    used_by = 40
    for i in range(n):
        if frequency is Frequency.WEEK:
            start, end = first + timedelta(weeks=i), first + timedelta(weeks=i, days=6)
        elif frequency is Frequency.DAY:
            start = end = first + timedelta(days=i)
        else:
            year, month = divmod(7 + i, 12)
            start = date(2026 + year, month + 1, 1)
            nxt = date(2026 + (year if month < 11 else year + 1), (month + 1) % 12 + 1, 1)
            end = nxt - timedelta(days=1)
        delta = (25, 40, -3, 60, 12, 80)[i % 6]
        stars += delta
        records.append(
            Record(
                start,
                end,
                stars,
                None if i == 0 else delta,
                1234 * (i + 1) if downloads and i != 3 else None,
                used_by + i * (2 - i % 3),
            )
        )
    return State(2, frequency, 7, "acme/widget", "acme-widget", date(2026, 8, 3), tuple(records))


def test_render_is_deterministic_and_matches_golden() -> None:
    text = render_svg(sample_state(), Presentation())
    assert text == render_svg(sample_state(), Presentation())
    assert text == GOLDEN.read_text()


@pytest.mark.parametrize("frequency", list(Frequency))
@pytest.mark.parametrize("theme", list(Theme))
@pytest.mark.parametrize(
    "show", [tuple(Metric), (Metric.STARS,), (Metric.USED_BY,), (Metric.DOWNLOADS,), (Metric.STARS, Metric.USED_BY)]
)
def test_every_combination_is_well_formed_xml(frequency: Frequency, theme: Theme, show: tuple[Metric, ...]) -> None:
    state = sample_state(frequency)
    text = render_svg(
        state, Presentation(show=show, theme=theme, periods=12, background="navy" if theme is Theme.DARK else None)
    )
    root = ET.fromstring(text)
    assert root.attrib["role"] == "img"
    assert parse_state(text) == state  # the picture is also the database, whatever is drawn


def test_empty_history_renders_placeholder() -> None:
    state = State(2, Frequency.WEEK, 7, "acme/widget", None, None, ())
    text = render_svg(state, Presentation())
    ET.fromstring(text)
    assert "Awaiting first completed week" in text
    assert "will appear" in text


def test_negative_delta_uses_negative_color_and_gap_breaks_the_line() -> None:
    text = render_svg(sample_state(), Presentation())
    assert "#e85d75" in text  # the -3 stars bar
    assert text.count("<polyline") == 2  # periods 0-2 and 4-5; period 3 has no downloads and breaks the line
    assert text.count('class="ring"') == 5  # one point per period that has downloads


def test_title_and_description_carry_exact_counts() -> None:
    state = sample_state()
    text = render_svg(state, Presentation(title="My <title> & co"))
    root = ET.fromstring(text)
    desc = next(e for e in root if e.tag.endswith("desc")).text
    latest = state.history[-1]
    assert f"{latest.stars:,}" in desc
    assert f"{latest.downloads:,}" in desc
    assert next(e for e in root if e.tag.endswith("title")).text == "My <title> & co"


def test_window_shows_only_the_latest_periods() -> None:
    text = render_svg(sample_state(n=6), Presentation(periods=2))
    assert text.count('class="ring"') == 2
    assert "Aug 9" not in text  # the first period's end label is outside the window


def test_state_element_survives_hostile_text() -> None:
    state = sample_state()
    text = render_svg(state, Presentation(title='"><script>x</script>&#1;'))
    ET.fromstring(text)
    assert "<script" not in text
    assert parse_state(text) == state


def test_skipped_period_breaks_the_downloads_line() -> None:
    state = sample_state(n=6)
    first, second, _, _, fifth, sixth = state.history  # weeks 2 and 3 were never recorded; all kept have downloads
    kept = (
        first,
        second,
        Record(fifth.start, fifth.end, fifth.stars, None, fifth.downloads, fifth.used_by),  # no prior week: no delta
        sixth,
    )
    gapped = State(2, Frequency.WEEK, 7, "acme/widget", "acme-widget", date(2026, 8, 3), kept)
    text = render_svg(gapped, Presentation())
    assert text.count("<polyline") == 2  # 0-1 and 4-5 are not joined across the skipped weeks
    assert text.count('class="ring"') == 4  # every reading still gets its own marker
