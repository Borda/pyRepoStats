"""Drawing: deterministic output, valid XML for every presentation, no markup from any text value."""

import re
from datetime import date, timedelta
from pathlib import Path

import defusedxml.ElementTree as ET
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
    return State(2, frequency, 7, "acme/widget", "acme-widget", records[0].start, tuple(records))


def test_render_is_deterministic_and_matches_golden() -> None:
    text = render_svg(sample_state(), Presentation())
    assert text == render_svg(sample_state(), Presentation())
    assert text == GOLDEN.read_text(encoding="utf-8")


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


def axis_labels(state: State, axis_x: str) -> list[str | None]:
    """Return the tick labels drawn at the horizontal position of one axis (88: bars, 1112: downloads)."""
    texts = ET.fromstring(render_svg(state, Presentation())).iter("{http://www.w3.org/2000/svg}text")
    return [text.text for text in texts if text.get("x") == axis_x]


def one_week(value: int) -> State:
    """Build a one-week state whose new stars and downloads both equal ``value``."""
    week = date(2026, 8, 3)
    record = Record(week, week + timedelta(days=6), value, value, value, 0)
    return State(2, Frequency.WEEK, 7, "acme/widget", "acme-widget", week, (record,))


@pytest.mark.parametrize(
    ("value", "axis_x", "labels"),
    [
        pytest.param(1, "88", ["+0", "+1", "+2"], id="bars-one-unit"),
        pytest.param(1, "1112", ["0", "1", "2"], id="downloads-one-unit"),
        pytest.param(3, "88", ["+0", "+2", "+4"], id="bars-odd-span"),
        pytest.param(3, "1112", ["0", "2", "4"], id="downloads-odd-span"),
        pytest.param(10**15, "88", ["+0", "+500T", "+1000T"], id="bars-largest"),
        pytest.param(10**15, "1112", ["0", "500T", "1000T"], id="downloads-largest"),
    ],
)
def test_axis_labels_each_gridline_with_own_value(value: int, axis_x: str, labels: list[str]) -> None:
    assert axis_labels(one_week(value), axis_x) == labels


@pytest.mark.parametrize(
    ("axis_x", "labels"),
    [pytest.param("88", ["+0", "+1", "+2"], id="bars"), pytest.param("1112", ["0", "1", "2"], id="downloads")],
)
def test_empty_history_labels_each_gridline_with_own_value(axis_x: str, labels: list[str]) -> None:
    assert axis_labels(State(2, Frequency.WEEK, 7, "acme/widget", None, None, ()), axis_x) == labels


def parse_label(text: str) -> float:
    """Read a tick label such as ``+1.3k`` back as a number."""
    unit = {"k": 10**3, "M": 10**6, "B": 10**9, "T": 10**12}.get(text[-1], 1)
    return round(float(text.rstrip("kMBT").replace(",", "")) * unit)


@pytest.mark.parametrize(
    "value",
    [1, 3, 7, 99, 101, 999, 1_001, 1_198, 5_555, 9_999, 54_321, 99_999, 123_456, 999_999, 7_654_321, 10**15 - 1],
)
def test_downloads_point_sits_at_height_its_labels_give(value: int) -> None:
    bottom, middle, top = (parse_label(label) for label in axis_labels(one_week(value), "1112"))
    assert (bottom, middle * 2) == (0, top)
    point = ET.fromstring(render_svg(one_week(value), Presentation())).find(".//*[@class='ring']")
    assert float(point.attrib["cy"]) == pytest.approx(530 - value / top * 290, abs=0.06)


def weeks_changing_by(*changes: int) -> State:
    """Build contiguous weeks whose new stars are ``changes``, after a first week without a change."""
    stars, records = 10**14, []
    for index, change in enumerate((0, *changes)):
        start = date(2026, 8, 3) + timedelta(weeks=index)
        stars += change
        records.append(Record(start, start + timedelta(days=6), stars, change if index else None, None, None))
    return State(2, Frequency.WEEK, 7, "acme/widget", None, None, tuple(records))


@pytest.mark.parametrize(
    "changes",
    [(1_198,), (-5, 1_198), (1, 1_000), (-1, 999_999), (-7_654_321, -3), (-(10**14), 10**14), (0, 5)],
)
def test_bar_stands_on_zero_at_height_its_labels_give(changes: tuple[int, ...]) -> None:
    root = ET.fromstring(render_svg(weeks_changing_by(*changes), Presentation(show=(Metric.STARS,))))
    texts = root.iter("{http://www.w3.org/2000/svg}text")
    bottom, middle, top = (parse_label(text.text) for text in texts if text.get("x") == "88")
    assert middle * 2 == bottom + top
    zero_y = 530 + bottom / (top - bottom) * 290
    bars = root.find(".//*[@id='bars']")
    for change, bar in zip(changes, bars, strict=True):
        y, height = float(bar.attrib["y"]), float(bar.attrib["height"])
        assert height == pytest.approx(max(abs(change) / (top - bottom) * 290, 1.0), abs=0.06)
        # a gain (and no change) ends on the zero line from above, a loss starts on it
        assert (y if change < 0 else y + height) == pytest.approx(zero_y, abs=0.11)


def title_element(title: str):
    """Return the drawn heading of a sample rendered with ``title``."""
    root = ET.fromstring(render_svg(sample_state(), Presentation(title=title)))
    return next(text for text in root.iter("{http://www.w3.org/2000/svg}text") if text.text == title)


@pytest.mark.parametrize(
    ("glyph", "advance_em"),  # advance in DejaVu Sans Bold, the first font the drawing names
    [("W", 1.103), ("d", 0.716), ("0", 0.696), ("#", 0.838), ("œ", 1.094), ("ж", 0.995)],
)
def test_longest_title_fits_image_without_distortion(glyph: str, advance_em: float) -> None:
    drawn = title_element(glyph * 80)
    assert 56 + float(drawn.attrib["font-size"]) * advance_em * 80 <= 1200
    assert "textLength" not in drawn.attrib


def test_accented_title_is_as_large_as_plain_one() -> None:
    plain, accented = "Wochentliches Wachstum von Borda/pyRepoStats", "Wöchentliches Wachstum von Borda/pyRepoStats"
    assert title_element(accented).attrib["font-size"] == title_element(plain).attrib["font-size"]


def style_of(view: Presentation) -> str:
    """Return the CSS of a rendered sample."""
    return ET.fromstring(render_svg(sample_state(), view)).find("{http://www.w3.org/2000/svg}style").text


@pytest.mark.parametrize(
    ("theme", "background", "text_color"),
    [
        pytest.param(Theme.LIGHT, "#0b0b0b", "#ffffff", id="dark-under-light-theme"),
        pytest.param(Theme.DARK, "white", "#000000", id="light-under-dark-theme"),
        pytest.param(Theme.AUTO, "#000", "#ffffff", id="dark-under-auto-theme"),
        pytest.param(Theme.LIGHT, "teal", "#ffffff", id="mid-dark"),
        pytest.param(Theme.LIGHT, "#808080", "#000000", id="mid-gray"),
    ],
)
def test_background_override_picks_readable_text_color(theme: Theme, background: str, text_color: str) -> None:
    style = style_of(Presentation(theme=theme, background=background))
    # every text class, in every rule: no color scheme and no muted shade brings a second color back
    assert set(re.findall(r"\.(?:tx|mu|lg|em)\{fill:(#[0-9a-f]+)\}", style)) == {text_color}


def test_transparent_background_keeps_theme_text() -> None:
    assert re.findall(r"\.tx\{fill:(#[0-9a-f]+)\}", style_of(Presentation(background="transparent"))) == ["#0b0b0b"]


def test_empty_history_renders_placeholder() -> None:
    state = State(2, Frequency.WEEK, 7, "acme/widget", None, None, ())
    text = render_svg(state, Presentation())
    ET.fromstring(text)
    assert "Awaiting first completed week" in text
    assert "will appear" in text


def test_negative_star_delta_uses_negative_color() -> None:
    assert "#e85d75" in render_svg(sample_state(), Presentation(show=(Metric.STARS,)))  # the -3 stars bar


def test_missing_downloads_break_the_line() -> None:
    text = render_svg(sample_state(), Presentation())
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


@pytest.mark.parametrize("theme", list(Theme))
def test_axis_captions_use_the_themed_text_class_and_keep_user_colors_on_swatches(theme: Theme) -> None:
    view = Presentation(theme=theme, stars_color="#112233", used_by_color="#445566", downloads_color="#778899")
    root = ET.fromstring(render_svg(sample_state(), view))
    ns = "{http://www.w3.org/2000/svg}"
    captions = [e for e in root.iter(f"{ns}text") if e.get("y") == "221"]
    assert [e.text for e in captions] == ["NEW STARS", "NEW USED BY", "WEEKLY DOWNLOADS"]
    assert all(e.get("class") == "lg" and e.get("fill") is None for e in captions)  # themed, never an inline fill
    swatches = {e.get("fill") for e in root.iter(f"{ns}rect") if e.get("y") == "211"}
    assert swatches == {"#112233", "#445566", "#778899"}


def test_auto_theme_puts_dark_rule_of_themed_class_inside_media_query() -> None:
    root = ET.fromstring(render_svg(sample_state(), Presentation(theme=Theme.AUTO)))
    style = next(e for e in root.iter("{http://www.w3.org/2000/svg}style")).text or ""
    assert ".lg{fill:" in style.split("@media")[1]


def _tick_labels(text: str) -> list[str]:
    """Return the period labels drawn under the plot."""
    return [e.text or "" for e in ET.fromstring(text).iter() if e.tag.endswith("text") and e.get("y") == "552"]


def test_labels_are_thinned_for_many_periods_but_every_period_is_drawn() -> None:
    state = sample_state(Frequency.DAY, n=200)
    text = render_svg(state, Presentation(periods=200))
    labels = _tick_labels(text)
    assert 0 < len(labels) < 40  # 200 labels of 12 px text would be 5 px apart
    assert labels[-1] == "Feb 18"  # the latest period always keeps its label
    assert text.count('class="ring"') == 199  # every period with downloads is still drawn (the sample lacks one)


@pytest.mark.parametrize("frequency", [Frequency.WEEK, Frequency.MONTH])
def test_default_windows_keep_every_label(frequency: Frequency) -> None:
    assert len(_tick_labels(render_svg(sample_state(frequency, 12), Presentation()))) == 12


def test_daily_labels_are_thinned_when_they_would_overlap() -> None:
    daily = _tick_labels(render_svg(sample_state(Frequency.DAY, 30), Presentation(periods=30)))
    assert daily[-1] == "Sep 1"  # two-digit-day labels are wider than the 33 px slot of 30 daily periods, so thinned
    assert len(daily) < 30
