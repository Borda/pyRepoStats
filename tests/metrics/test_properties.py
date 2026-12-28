"""Properties over generated inputs: the state round trip, XML safety of rendering and hostile upstream text."""

from datetime import date, timedelta
from unittest import mock

import defusedxml.ElementTree as ET
from hypothesis import given, settings
from hypothesis import strategies as st

from repo_stats.metrics.common import Frequency, MetricsError, has_forbidden_char
from repo_stats.metrics.periods import completed_period
from repo_stats.metrics.render import Presentation, render_svg
from repo_stats.metrics.sources import Endpoints, Requester, fetch_used_by
from repo_stats.metrics.state import (
    Record,
    State,
    UnreadablePriorFileError,
    parse_state,
    serialize_state,
    validate_state,
)

# fixed seeds keep the jobs of the CI matrix reproducible; one generated example takes milliseconds
PROPERTY = settings(max_examples=150, deadline=None, derandomize=True)

COUNT = st.integers(min_value=0, max_value=10**6)
#: Text a validated input can carry: no control character and no code point XML 1.0 cannot hold.
TEXT = st.text(max_size=80).filter(lambda text: not has_forbidden_char(text))
DEPENDENTS_PATH = "/o/r/network/dependents"
#: A label of the dependents link: markup and character references, among them runs of digits past the limit of ``int``.
LABEL = st.lists(
    st.one_of(
        st.text(alphabet="&#x;0123456789abcdefABCDEF, <>/\"'=", max_size=20),
        st.integers(1, 5000).map(lambda digits: "1" * digits),
        st.integers(1, 5000).map(lambda digits: f"&#{'1' * digits};"),
    ),
    max_size=4,
).map("".join)


@st.composite
def states(draw: st.DrawFn) -> State:
    """Draw a valid schema 2 state of any frequency: gaps, missing values and an empty history included."""
    frequency = draw(st.sampled_from(Frequency))
    days = st.dates(min_value=date(1971, 1, 1), max_value=date(2100, 12, 31))
    periods = sorted({completed_period(day, frequency) for day in draw(st.lists(days, max_size=8))})
    package = draw(st.sampled_from([None, "my-package"]))
    history: list[Record] = []
    for start, end in periods:
        previous = history[-1] if history else None
        contiguous = previous is not None and start == previous.end + timedelta(days=1)
        stars = draw(COUNT)
        new_stars = stars - previous.stars if contiguous and previous else None
        downloads = draw(st.none() | COUNT) if package else None
        history.append(Record(start, end, stars, new_stars, downloads, draw(st.none() | COUNT)))
    since = history[0].start if package and history else None
    return State(2, frequency, draw(st.integers(1, 10**9)), "owner/name", package, since, tuple(history))


@PROPERTY
@given(state=states(), window=st.integers(1, 200), title=st.none() | TEXT)
def test_rendered_file_is_xml_and_reads_back_as_its_state(state: State, window: int, title: str | None) -> None:
    validate_state(state)
    document = render_svg(state, Presentation(title=title, periods=window))
    ET.fromstring(document)
    assert parse_state(document) == state
    assert serialize_state(parse_state(document)) == serialize_state(state)


@PROPERTY
@given(state=states(), start=st.integers(0, 10_000), cut=st.integers(0, 40), junk=st.text(max_size=40))
def test_edited_file_is_a_valid_state_or_an_unreadable_prior_file(
    state: State, start: int, cut: int, junk: str
) -> None:
    document = render_svg(state, Presentation())
    edited = document[:start] + junk + document[start + cut :]
    try:
        read = parse_state(edited)
    except UnreadablePriorFileError:
        return
    validate_state(read)


@PROPERTY
@given(label=LABEL, page=st.text(max_size=300))
def test_dependents_page_gives_a_count_or_a_metrics_error(label: str, page: str) -> None:
    link = f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">{label} Repositories</a>'
    requester = mock.Mock(spec=Requester)
    requester.get.return_value = (page + link + page).encode()
    try:
        count = fetch_used_by(requester, Endpoints(), "o/r")
    except MetricsError:
        return
    assert count >= 0
