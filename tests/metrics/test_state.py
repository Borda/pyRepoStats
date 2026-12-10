"""State schema, reader rules, bounds and adoption of a v1 file written by the source generator."""

import json
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import pytest
from conftest import DEPENDENTS_PATH, PACKAGE, REPO, Harness, Reply, github_payload, pypistats_payload

from repo_stats.metrics.common import MAX_NUMBER, Frequency, MetricsError
from repo_stats.metrics.render import Presentation, render_svg
from repo_stats.metrics.state import (
    MAX_V1_BYTES,
    MAX_V2_BYTES,
    Record,
    State,
    UnreadablePriorFileError,
    parse_state,
    serialize_state,
)


def v1_svg(repository: str, package: str, weeks: list[tuple[date, int, int | None, int, int | None]]) -> str:
    """Write a file in the source generator's v1 layout; ``weeks`` are (start, stars, new_stars, downloads, used_by)."""
    history = []
    for start, stars, new_stars, downloads, used_by in weeks:
        item = {
            "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
            "stars_total": stars,
            "new_stars": new_stars,
            "downloads": downloads,
        }
        if used_by is not None:
            item["used_by"] = used_by
        history.append(item)
    payload = {"schema_version": 1, "repository": repository, "package": package, "history": history}
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    element = f'<metadata id="weekly-metrics-state">{body}</metadata>'
    return f'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg">{element}</svg>\n'


V1_WEEKS = [
    (date(2026, 10, 19), 50, None, 999, None),
    (date(2026, 10, 26), 60, 10, 999, 5),
    (date(2026, 11, 2), 75, 15, 999, 6),
]


def make_state(n: int = 1, **overrides: object) -> State:
    """Build a valid weekly v2 state with ``n`` contiguous periods."""
    start = date(2026, 1, 5)
    records = []
    for i in range(n):
        first = start + timedelta(weeks=i)
        records.append(Record(first, first + timedelta(days=6), 10 + i, None if i == 0 else 1, 5, 2))
    fields = {"schema": 2, "frequency": Frequency.WEEK, "repository_id": 7, "repository": "o/r", "package": None,
              "package_since": None, "history": tuple(records)}  # fmt: skip
    return State(**{**fields, **overrides})  # type: ignore[arg-type]


def test_v2_round_trip_is_equal() -> None:
    state = make_state(3, package="pkg", package_since=date(2026, 1, 5))
    assert parse_state(f'<metadata id="weekly-metrics-state">{serialize_state(state)}</metadata>') == state


def test_v1_file_is_read_as_weekly_and_normalizes_package() -> None:
    state = parse_state(v1_svg("Acme/Widget", "Acme_Widget", V1_WEEKS))
    assert (state.schema, state.frequency, state.repository_id, state.package) == (1, Frequency.WEEK, None, PACKAGE)
    assert state.history[0].used_by is None


@pytest.mark.parametrize(
    ("payload", "cause"),
    [
        ('{"schema_version":2}&nbsp;', "unsupported reference"),
        ('{"schema_version":2}&#1;', "unsupported reference"),
        ('{"schema_version":2}]]>', "unsupported reference"),
        ('{"schema_version":2}<x/>', "exactly one plain"),
        ("not json", "invalid"),
        ('{"schema_version":3,"history":[]}', "unknown schema_version"),
        ('{"schema_version":true}', "unknown schema_version"),
        ("[]", "invalid"),
    ],
)
def test_unreadable_payloads_refused(payload: str, cause: str) -> None:
    with pytest.raises(UnreadablePriorFileError, match=cause) as caught:
        parse_state(f'<metadata id="weekly-metrics-state">{payload}</metadata>')
    assert "remove the file or write to a new `output`" in str(caught.value)


def test_extra_attributes_and_missing_or_duplicate_elements_refused() -> None:
    good = serialize_state(make_state())
    with pytest.raises(UnreadablePriorFileError):
        parse_state(f'<metadata id="weekly-metrics-state" x="1">{good}</metadata>')
    with pytest.raises(UnreadablePriorFileError):
        parse_state("<svg/>")
    with pytest.raises(UnreadablePriorFileError):
        parse_state(f'<metadata id="weekly-metrics-state">{good}</metadata>' * 2)


def test_only_three_entity_references_are_decoded() -> None:
    good = serialize_state(make_state()).replace('"o/r"', '"o&amp;r"')
    with pytest.raises(UnreadablePriorFileError):  # decoded name `o&r` is not a valid repository
        parse_state(f'<metadata id="weekly-metrics-state">{good}</metadata>')


def test_number_above_bound_rejected_on_read_and_write() -> None:
    state = make_state(1)
    bad = State(
        **{**state.__dict__, "history": (Record(date(2026, 1, 5), date(2026, 1, 11), MAX_NUMBER + 1, None, 5, 2),)}
    )
    with pytest.raises(MetricsError):
        serialize_state(bad)
    text = serialize_state(state).replace('"stars":10', f'"stars":{MAX_NUMBER + 1}')
    with pytest.raises(UnreadablePriorFileError):
        parse_state(f'<metadata id="weekly-metrics-state">{text}</metadata>')


def test_reader_caps_depend_on_schema() -> None:
    padding = " " * (MAX_V2_BYTES + 1)
    with pytest.raises(UnreadablePriorFileError, match="larger"):
        parse_state(f'<metadata id="weekly-metrics-state">{serialize_state(make_state())}</metadata>{padding}')
    v1 = v1_svg("acme/widget", PACKAGE, V1_WEEKS)
    parse_state(v1)
    with pytest.raises(UnreadablePriorFileError, match="v1 file is larger"):
        parse_state(v1, size=MAX_V1_BYTES + 1)


def test_worst_case_record_fits_the_stated_byte_bound() -> None:
    top = Record(date(2026, 1, 5), date(2026, 1, 11), MAX_NUMBER, MAX_NUMBER, MAX_NUMBER, MAX_NUMBER)
    low = Record(date(2026, 1, 12), date(2026, 1, 18), 0, -MAX_NUMBER, MAX_NUMBER, MAX_NUMBER)
    base = make_state(0)
    one = len(serialize_state(State(**{**base.__dict__, "history": (top,)})))
    two = len(serialize_state(State(**{**base.__dict__, "history": (top, low)})))
    assert two - one - 1 <= 206


def test_worst_case_history_renders_small_and_reads_back() -> None:
    state = make_state(2000)
    records = tuple(
        Record(
            r.start,
            r.end,
            MAX_NUMBER if i == 0 else 0,
            None if i == 0 else (-MAX_NUMBER if i == 1 else 0),
            MAX_NUMBER,
            MAX_NUMBER,
        )
        for i, r in enumerate(state.history)
    )
    state = State(**{**state.__dict__, "history": records})
    text = render_svg(state, Presentation(title="x" * 80, periods=200))
    assert len(text.encode()) < 1_000_000
    ET.fromstring(text)
    assert parse_state(text) == state


# ---- adoption of a v1 file ------------------------------------------------------------------------------------------


def adopt(harness: Harness, svg: str, *argv: str, today: str = "2026-11-18") -> int:
    """Place a v1 file at ``output`` and run."""
    harness.svg.parent.mkdir(parents=True, exist_ok=True)
    harness.svg.write_text(svg, encoding="utf-8")
    return harness.run(f"--package={PACKAGE}", *argv, today=today)


def test_adoption_keeps_every_prior_record_except_recomputed_downloads(harness: Harness) -> None:
    harness.script_ok(stars=100, used_by="9", downloads_from=date(2026, 11, 2))
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS)) == 0
    state = parse_state(harness.svg.read_text(encoding="utf-8"))
    assert (state.schema, state.repository_id, state.repository, state.package_since) == (
        2,
        4242,
        REPO,
        date(2026, 10, 19),
    )
    old = {r.start: r for r in parse_state(v1_svg(REPO, PACKAGE, V1_WEEKS)).history}
    for record in state.history[:3]:
        before = old[record.start]
        assert (record.stars, record.new_stars, record.used_by) == (before.stars, before.new_stars, before.used_by)
    assert [r.downloads for r in state.history] == [999, 999, 70, 70]  # covered weeks recomputed, older keep v1
    assert state.history[3].new_stars == 25  # baseline of the carried newest week (75) survives


def test_adoption_via_rename_lookup_and_mismatch(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", github_payload(1))  # same id as the requested repository
    assert adopt(harness, v1_svg("acme/old", PACKAGE, V1_WEEKS)) == 0
    harness.svg.unlink()
    harness.server.reply("/repos/acme/old", github_payload(1, repo_id=555, name="acme/old"))
    before = v1_svg("acme/old", PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    assert harness.svg.read_text(encoding="utf-8") == before
    harness.server.reply("/repos/acme/old", Reply(404, b"{}"))
    assert adopt(harness, before) == 1


def test_v1_repository_id_mismatch_is_replaced_by_reset_but_unresolvable_name_is_not(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", github_payload(1, repo_id=555, name="acme/old"))
    before = v1_svg("acme/old", PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    assert harness.svg.read_text(encoding="utf-8") == before  # refused without reset, file untouched
    assert adopt(harness, before, "--reset") == 0
    state = parse_state(harness.svg.read_text(encoding="utf-8"))
    assert (state.schema, state.repository_id, state.repository, len(state.history)) == (2, 4242, REPO, 1)
    assert "reset discarded the history (the stored repository name belongs to a different repository)" in (
        harness.workspace / "_summary.md"
    ).read_text(encoding="utf-8")
    harness.server.reply("/repos/acme/old", Reply(404, b"{}"))
    assert adopt(harness, before, "--reset") == 1  # an unresolvable name stays a hard refusal
    assert harness.svg.read_text(encoding="utf-8") == before


def test_adoption_keeps_all_periods_above_limit_then_next_run_trims(harness: Harness) -> None:
    harness.script_ok(downloads_to=date(2026, 12, 1))
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS), "--history-limit=2", "--periods=2") == 0
    assert len(parse_state(harness.svg.read_text(encoding="utf-8")).history) == 4
    assert adopt_rerun(harness, "2026-11-18") == 4  # a rerun of the same period appends nothing and keeps all
    assert adopt_rerun(harness, "2026-11-25") == 2
    assert "retention dropped 3" in (harness.workspace / "_summary.md").read_text(encoding="utf-8")


def adopt_rerun(harness: Harness, today: str) -> int:
    """Run again on the written file and return the number of kept periods."""
    assert harness.run(f"--package={PACKAGE}", "--history-limit=2", "--periods=2", today=today) == 0
    return len(parse_state(harness.svg.read_text(encoding="utf-8")).history)


def test_empty_v1_history_adopts_and_sets_package_since(harness: Harness) -> None:
    harness.script_ok()
    assert parse_state(v1_svg(REPO, PACKAGE, [])).package_since is None
    assert adopt(harness, v1_svg(REPO, PACKAGE, [])) == 0
    state = parse_state(harness.svg.read_text(encoding="utf-8"))
    assert state.package_since == date(2026, 11, 9)
    assert state.history[0].downloads == 70


def test_v1_package_mismatch_refuses(harness: Harness) -> None:
    harness.script_ok()
    harness.svg.parent.mkdir(parents=True)
    harness.svg.write_text(v1_svg(REPO, "another", V1_WEEKS), encoding="utf-8")
    assert harness.run(f"--package={PACKAGE}") == 1


def test_render_only_on_v1_keeps_state_and_layout(harness: Harness) -> None:
    harness.svg.parent.mkdir(parents=True)
    source = v1_svg(REPO, PACKAGE, V1_WEEKS)
    harness.svg.write_text(source, encoding="utf-8")
    assert harness.run("--render-only", "--stars-color=#123456") == 0
    text = harness.svg.read_text(encoding="utf-8")
    assert '"schema_version":1' in text
    assert "#123456" in text
    assert parse_state(text) == parse_state(source)
    assert harness.server.requests == []


def test_large_v1_adoption_writes_small_enough_file(harness: Harness) -> None:
    harness.script_ok(downloads_from=date(2026, 11, 2))
    first = date(1700, 1, 4)  # a Monday
    weeks = [(first + timedelta(weeks=i), 0, None if i == 0 else 0, 0, None) for i in range(10_000)]
    svg = v1_svg(REPO, PACKAGE, weeks)
    assert MAX_V1_BYTES * 0.9 < len(svg.encode()) <= MAX_V1_BYTES
    assert adopt(harness, svg) == 0
    size = harness.svg.stat().st_size
    assert size < MAX_V2_BYTES
    assert len(parse_state(harness.svg.read_text(encoding="utf-8"), size).history) == 10_001


def test_render_only_on_v1_file_near_cap_refuses_rather_than_write_unreadable_file(harness: Harness) -> None:
    first = date(1700, 1, 4)  # a Monday
    weeks = [(first + timedelta(weeks=i), 0, None if i == 0 else 0, 0, None) for i in range(10_400)]
    source = v1_svg(REPO, PACKAGE, weeks)
    assert MAX_V1_BYTES - 5_000 < len(source.encode()) <= MAX_V1_BYTES  # readable, but drawing pushes it over
    harness.svg.parent.mkdir(parents=True)
    harness.svg.write_text(source, encoding="utf-8")
    assert harness.run("--render-only", "--stars-color=#123456") == 1
    assert harness.svg.read_text(encoding="utf-8") == source  # the original file stays untouched
    assert harness.outputs() == {}
    assert harness.server.requests == []


def test_v1_above_cap_is_unreadable_prior_file(harness: Harness) -> None:
    harness.script_ok()
    svg = v1_svg(REPO, PACKAGE, V1_WEEKS)
    harness.svg.parent.mkdir(parents=True)
    harness.svg.write_text(svg + " " * (MAX_V1_BYTES + 1), encoding="utf-8")
    assert harness.run(f"--package={PACKAGE}", "--reset") == 1


def test_unreadable_prior_files_fail_even_with_reset(harness: Harness) -> None:
    harness.script_ok()
    harness.svg.parent.mkdir(parents=True)
    for content in ("<svg/>", '<metadata id="weekly-metrics-state">{</metadata>'):
        harness.svg.write_text(content, encoding="utf-8")
        assert harness.run("--reset") == 1
        assert harness.svg.read_text(encoding="utf-8") == content


def test_package_field_payload_normalized_comparison(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(
        f"/api/packages/{PACKAGE}/overall",
        pypistats_payload(date(2026, 6, 1), date(2026, 11, 17), package="Acme_Widget"),
    )
    assert harness.run("--package=ACME-widget") == 0
    assert parse_state(harness.svg.read_text(encoding="utf-8")).history[0].downloads == 70
    assert harness.server.count(DEPENDENTS_PATH) == 1
