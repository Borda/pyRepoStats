"""State schema, reader rules, bounds and adoption of a v1 file written by the source generator."""

import json
import re
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import defusedxml.ElementTree as ET
import pytest
from conftest import (
    DEPENDENTS_PATH,
    PACKAGE,
    REPO,
    V1_WEEKS,
    Harness,
    Reply,
    adopt,
    github_payload,
    pypistats_payload,
    v1_svg,
)

from repo_stats.metrics.common import MAX_NUMBER, Frequency, MetricsError
from repo_stats.metrics.render import Presentation, render_svg
from repo_stats.metrics.state import (
    MAX_V1_BYTES,
    MAX_V2_BYTES,
    Record,
    State,
    UnreadablePriorFileError,
    parse_state,
    read_prior_state,
    serialize_state,
    validate_state,
)


def make_state(n: int = 1, **overrides: object) -> State:
    """Build a valid weekly v2 state with ``n`` contiguous periods."""
    start = date(2026, 1, 5)
    records = []
    for i in range(n):
        first = start + timedelta(weeks=i)
        records.append(Record(first, first + timedelta(days=6), 10 + i, None if i == 0 else 1, 5, 2))
    fields = {"schema": 2, "frequency": Frequency.WEEK, "repository_id": 7, "repository": "o/r", "package": "p",
              "package_since": start, "history": tuple(records)}  # fmt: skip
    return State(**{**fields, **overrides})  # type: ignore[arg-type]


def wrap(payload: str) -> str:
    """Put a payload into the state element."""
    return f'<metadata id="weekly-metrics-state">{payload}</metadata>'


def zero_weeks(n: int) -> list[tuple[date, int, int | None, int, int | None]]:
    """Build ``n`` v1 weeks of zeros, to fill a file up to a size cap."""
    first = date(1700, 1, 4)  # a Monday
    return [(first + timedelta(weeks=i), 0, None if i == 0 else 0, 0, None) for i in range(n)]


GOOD = serialize_state(make_state())


def test_v2_round_trip_is_equal() -> None:
    state = make_state(3, package="pkg", package_since=date(2026, 1, 5))
    assert parse_state(wrap(serialize_state(state))) == state


def test_v1_file_is_read_as_weekly_and_normalizes_package() -> None:
    state = parse_state(v1_svg("Acme/Widget", "Acme_Widget", V1_WEEKS))
    assert (state.schema, state.frequency, state.repository_id, state.package) == (1, Frequency.WEEK, None, PACKAGE)
    assert state.history[0].used_by is None


@pytest.mark.parametrize(
    ("payload", "cause"),
    [
        ('{"schema_version":2}&quot;', "unsupported reference"),
        ('{"schema_version":2}&#34;', "unsupported reference"),
        ('{"schema_version":2}&nbsp;', "not well-formed XML"),
        ('{"schema_version":2}&#1;', "not well-formed XML"),
        ('{"schema_version":2}]]>', "not well-formed XML"),
        ('{"schema_version":2}<x/>', "exactly one plain"),
        ('{"schema_version":2}<!-- x -->', "exactly one plain"),
        ('<![CDATA[{"schema_version":2}]]>', "exactly one plain"),
        ("not json", "invalid"),
        ('{"schema_version":3,"history":[]}', "unknown schema_version"),
        ('{"schema_version":true}', "unknown schema_version"),
        ("[]", "invalid"),
    ],
)
def test_unreadable_payloads_refused(payload: str, cause: str) -> None:
    with pytest.raises(UnreadablePriorFileError, match=cause) as caught:
        parse_state(wrap(payload))
    assert "remove the file or write to a new `output`" in str(caught.value)


@pytest.mark.parametrize(
    ("document", "cause"),
    [
        pytest.param(
            f'<metadata id="weekly-metrics-state" x="1">{GOOD}</metadata>', "exactly one plain", id="extra-attribute"
        ),
        pytest.param("<svg/>", "exactly one plain", id="no-state-element"),
        pytest.param(f"<svg>{wrap(GOOD) * 2}</svg>", "exactly one plain", id="two-state-elements"),
        pytest.param(
            f"<svg>{wrap(GOOD)}<metadata id='weekly-metrics-state'>{GOOD}</metadata></svg>",
            "exactly one plain",
            id="second-element-single-quoted",
        ),
        pytest.param(
            f'<svg>{wrap(GOOD)}<g id="weekly-metrics-state"/></svg>', "exactly one plain", id="second-element-other-tag"
        ),
        # only three entity references are decoded, and the decoded name `o&r` is not a valid repository
        pytest.param(wrap(GOOD.replace('"o/r"', '"o&amp;r"')), "payload is invalid", id="decoded-repository-invalid"),
    ],
)
def test_unreadable_documents_refused(document: str, cause: str) -> None:
    with pytest.raises(UnreadablePriorFileError, match=cause):
        parse_state(document)


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(f"<svg><g a={wrap(GOOD)}/></svg>", id="inside-unterminated-tag"),
        pytest.param(f"<svg a='{wrap(GOOD)}'/>", id="inside-attribute-value"),
        pytest.param(f"<svg></svg>{wrap(GOOD)}", id="after-root-element"),
        pytest.param(f"<svg>{wrap(GOOD)}", id="root-not-closed"),
        pytest.param(f"<svg>{wrap(GOOD)}</g>", id="mismatched-end-tag"),
        pytest.param(f"<svg>{wrap(GOOD)} & </svg>", id="bare-ampersand"),
    ],
)
def test_state_in_document_that_is_not_xml_refused(document: str) -> None:
    with pytest.raises(ET.ParseError):
        ET.fromstring(document)  # the premise: an XML reader finds no element here
    with pytest.raises(UnreadablePriorFileError, match="not well-formed XML"):
        parse_state(document)


@pytest.mark.parametrize(
    "prefix",
    [
        pytest.param("\ufeff<svg>", id="byte-order-mark"),
        pytest.param("<svg><title>Wöchentlich ✓ 週</title>", id="multi-byte-text-before"),
    ],
)
def test_state_is_found_at_its_byte_position(prefix: str) -> None:
    assert parse_state(f"{prefix}{wrap(GOOD)}</svg>") == make_state()


def test_number_above_bound_rejected_on_read_and_write() -> None:
    state = make_state(1)
    bad = replace(state, history=(replace(state.history[0], stars=MAX_NUMBER + 1),))
    with pytest.raises(MetricsError, match="stars must be an integer between"):
        serialize_state(bad)
    text = serialize_state(state).replace('"stars":10', f'"stars":{MAX_NUMBER + 1}')
    with pytest.raises(UnreadablePriorFileError, match=r"payload is invalid \(MetricsError\)"):
        parse_state(wrap(text))


def test_reader_caps_depend_on_schema() -> None:
    padding = " " * (MAX_V2_BYTES + 1)
    with pytest.raises(UnreadablePriorFileError, match="larger"):
        parse_state(wrap(GOOD) + padding)
    v1 = v1_svg("acme/widget", PACKAGE, V1_WEEKS)
    parse_state(v1)
    with pytest.raises(UnreadablePriorFileError, match="v1 file is larger"):
        parse_state(v1, size=MAX_V1_BYTES + 1)


def test_worst_case_record_fits_the_stated_byte_bound() -> None:
    top = Record(date(2026, 1, 5), date(2026, 1, 11), MAX_NUMBER, MAX_NUMBER, MAX_NUMBER, MAX_NUMBER)
    low = Record(date(2026, 1, 12), date(2026, 1, 18), 0, -MAX_NUMBER, MAX_NUMBER, MAX_NUMBER)
    one = len(serialize_state(make_state(0, history=(top,))))
    two = len(serialize_state(make_state(0, history=(top, low))))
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
    state = replace(state, history=records)
    text = render_svg(state, Presentation(title="x" * 80, periods=200))
    assert len(text.encode()) < 1_000_000
    ET.fromstring(text)
    assert parse_state(text) == state


# ---- adoption of a v1 file ------------------------------------------------------------------------------------------


def test_adoption_keeps_every_prior_record_except_recomputed_downloads(harness: Harness) -> None:
    harness.script_ok(stars=100, used_by="9", downloads_from=date(2026, 11, 2))
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS)) == 0
    state = harness.state()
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


def test_adoption_follows_a_renamed_repository(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", github_payload(1))  # same id as the requested repository
    assert adopt(harness, v1_svg("acme/old", PACKAGE, V1_WEEKS)) == 0


def test_v1_repository_id_mismatch_is_refused_and_reset_replaces_it(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", github_payload(1, repo_id=555, name="acme/old"))
    before = v1_svg("acme/old", PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    assert harness.read_svg() == before  # refused without reset, file untouched
    assert adopt(harness, before, "--reset") == 0
    state = harness.state()
    assert (state.schema, state.repository_id, state.repository, len(state.history)) == (2, 4242, REPO, 1)
    assert "reset discarded the history (the stored repository name belongs to a different repository)" in (
        harness.summary()
    )


@pytest.mark.parametrize("argv", [pytest.param((), id="plain"), pytest.param(("--reset",), id="reset")])
@pytest.mark.parametrize("status", [404, 410])
def test_unresolvable_old_name_is_refused(
    harness: Harness, capsys: pytest.CaptureFixture[str], status: int, argv: tuple[str, ...]
) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", Reply(status, b"{}"))
    before = v1_svg("acme/old", PACKAGE, V1_WEEKS)
    assert adopt(harness, before, *argv) == 1
    assert f"does not resolve (HTTP {status})" in capsys.readouterr().err
    assert harness.read_svg() == before


@pytest.mark.parametrize("status", [429, 500, 502])
def test_temporary_old_name_failure_does_not_advise_removing_file(
    harness: Harness, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", Reply(status, b"{}"))
    before = v1_svg("acme/old", PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    error = capsys.readouterr().err
    assert f"HTTP {status}" in error
    assert "remove the file" not in error
    assert harness.read_svg() == before


def test_live_state_is_read_beside_commented_out_copy() -> None:
    element = wrap(GOOD)
    assert parse_state(f"<svg><!-- {element} -->{element}</svg>") == make_state()


def test_adoption_keeps_all_periods_above_limit_then_next_run_trims(harness: Harness) -> None:
    harness.script_ok(downloads_to=date(2026, 12, 1))
    limit = ("--history-limit=2", "--periods=2")
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS), *limit) == 0
    assert len(harness.state().history) == 4
    assert harness.run(f"--package={PACKAGE}", *limit) == 0
    assert len(harness.state().history) == 4  # a rerun of the same period appends nothing and keeps all
    assert harness.run(f"--package={PACKAGE}", *limit, today="2026-11-25") == 0
    assert len(harness.state().history) == 2
    assert "retention dropped 3" in harness.summary()


def test_empty_v1_history_adopts_and_sets_package_since(harness: Harness) -> None:
    harness.script_ok()
    assert parse_state(v1_svg(REPO, PACKAGE, [])).package_since is None
    assert adopt(harness, v1_svg(REPO, PACKAGE, [])) == 0
    state = harness.state()
    assert state.package_since == date(2026, 11, 9)
    assert state.history[0].downloads == 70


_NO_ELEMENT = "expected exactly one plain"
_INVALID = "the state payload is invalid"


@pytest.mark.parametrize(
    ("content", "argv", "message"),
    [
        pytest.param(
            v1_svg(REPO, "another", V1_WEEKS),
            (f"--package={PACKAGE}",),
            "package changed while recorded periods have downloads",
            id="v1-package-mismatch",
        ),
        pytest.param(
            v1_svg(REPO, PACKAGE, V1_WEEKS) + " " * (MAX_V1_BYTES + 1),
            (f"--package={PACKAGE}", "--reset"),
            "a schema v1 file is larger than",
            id="v1-above-size-cap",
        ),
        pytest.param("<svg/>", ("--reset",), _NO_ELEMENT, id="no-state-element"),
        pytest.param(wrap("{"), ("--reset",), _INVALID, id="broken-json"),
        pytest.param(wrap("[" * 100_000), ("--reset",), _INVALID, id="deeply-nested-json"),
        pytest.param(f"<svg><!-- {wrap(GOOD)} --></svg>", ("--reset",), _NO_ELEMENT, id="state-only-in-comment"),
        pytest.param(f"<svg><![CDATA[{wrap(GOOD)}]]></svg>", ("--reset",), _NO_ELEMENT, id="state-only-in-cdata"),
        pytest.param(f"<svg><?x {wrap(GOOD)} ?></svg>", ("--reset",), _NO_ELEMENT, id="state-only-in-instruction"),
        pytest.param(f"<svg></svg>{wrap(GOOD)}", ("--reset",), "not well-formed XML", id="state-after-root"),
        pytest.param(f"<!DOCTYPE svg><svg>{wrap(GOOD)}</svg>", ("--reset",), "declaration", id="doctype"),
        pytest.param(
            wrap(GOOD.replace('"schema_version":2', '"schema_version":2.0')),
            ("--reset",),
            "unknown schema_version",
            id="float-schema-version",
        ),
        pytest.param(
            wrap(GOOD.replace('"package":"p"', '"package":"Not_Normal"')),
            ("--reset",),
            _INVALID,
            id="unnormalized-package",
        ),
        pytest.param(wrap(GOOD.replace('"2026-01-11"', '"2026-W02-7"')), ("--reset",), _INVALID, id="iso-week-date"),
        pytest.param(
            wrap(GOOD.replace('"schema_version":2', '"schema_version":2,"schema_version":2')),
            ("--reset",),
            _INVALID,
            id="duplicate-key",
        ),
        pytest.param(wrap(GOOD.replace(",", ", ")), ("--reset",), _INVALID, id="not-as-written"),
        pytest.param(
            wrap(GOOD.replace('"package":"p"', '"package":null').replace('_since":"2026-01-05"', '_since":null')),
            ("--reset",),
            _INVALID,
            id="downloads-without-package",
        ),
        pytest.param(
            wrap(GOOD.replace('_since":"2026-01-05"', '_since":"2026-01-12"')),
            ("--reset",),
            _INVALID,
            id="downloads-before-package",
        ),
    ],
)
def test_unusable_prior_file_fails_and_stays_untouched(
    harness: Harness, capsys: pytest.CaptureFixture[str], content: str, argv: tuple[str, ...], message: str
) -> None:
    harness.script_ok()
    harness.write_svg(content)
    assert harness.run(*argv) == 1
    assert message in capsys.readouterr().err
    assert harness.read_svg() == content


def test_render_only_on_v1_keeps_state_and_layout(harness: Harness) -> None:
    source = v1_svg(REPO, PACKAGE, V1_WEEKS)
    harness.write_svg(source)
    assert harness.run("--render-only", '--colors={"stars": "#123456"}') == 0
    text = harness.read_svg()
    assert '"schema_version":1' in text
    assert "#123456" in text
    assert parse_state(text) == parse_state(source)
    assert harness.server.requests == []


def test_large_v1_adoption_writes_small_enough_file(harness: Harness) -> None:
    harness.script_ok(downloads_from=date(2026, 11, 2))
    svg = v1_svg(REPO, PACKAGE, zero_weeks(10_000))
    assert MAX_V1_BYTES * 0.9 < len(svg.encode()) <= MAX_V1_BYTES
    assert adopt(harness, svg) == 0
    size = harness.svg.stat().st_size
    assert size < MAX_V2_BYTES
    assert len(parse_state(harness.read_svg(), size).history) == 10_001


def test_render_only_on_v1_file_near_cap_refuses_rather_than_write_unreadable_file(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    source = v1_svg(REPO, PACKAGE, zero_weeks(10_400))
    assert MAX_V1_BYTES - 5_000 < len(source.encode()) <= MAX_V1_BYTES  # readable, but drawing pushes it over
    harness.write_svg(source)
    assert harness.run("--render-only", '--colors={"stars": "#123456"}') == 1
    assert "the rendered file would be" in capsys.readouterr().err
    assert harness.read_svg() == source  # the original file stays untouched
    assert harness.outputs() == {}
    assert harness.server.requests == []


def test_package_field_payload_normalized_comparison(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(
        f"/api/packages/{PACKAGE}/overall",
        pypistats_payload(date(2026, 6, 1), date(2026, 11, 17), package="Acme_Widget"),
    )
    assert harness.run("--package=ACME-widget") == 0
    assert harness.state().history[0].downloads == 70
    assert harness.server.count(DEPENDENTS_PATH) == 1


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param({"package": None}, "package_since requires a package", id="since-without-package"),
        pytest.param({"package": "Not_Normal"}, "normalized form", id="unnormalized-package"),
        pytest.param({"schema": 3}, "unknown schema_version", id="unknown-schema"),
        pytest.param({"repository_id": 0}, "repository id must be positive", id="zero-id"),
        pytest.param({"schema": 1}, "must be weekly, have no repository id", id="v1-with-id"),
        pytest.param({"schema": 1, "repository_id": None}, "has no package_since", id="v1-with-package-date"),
    ],
)
def test_invalid_state_field_refused(changes: dict, message: str) -> None:
    with pytest.raises(MetricsError, match=message):
        validate_state(make_state(0, **changes))


def test_package_since_after_newest_period_refused() -> None:
    state = make_state(1)
    record = replace(state.history[0], downloads=None)  # no download is recorded before package_since
    with pytest.raises(MetricsError, match="package_since must not be after the newest period"):
        validate_state(replace(state, package_since=date(2099, 1, 5), history=(record,)))


_FIRST_WEEK = Record(date(2026, 1, 5), date(2026, 1, 11), 10, None, None, None)


@pytest.mark.parametrize(
    ("history", "message"),
    [
        pytest.param((replace(_FIRST_WEEK, end=date(2026, 1, 10)),), "exactly one week", id="short-week"),
        pytest.param((_FIRST_WEEK, _FIRST_WEEK), "strictly chronological", id="repeated-week"),
        pytest.param(
            (_FIRST_WEEK, Record(date(2026, 1, 12), date(2026, 1, 18), 12, 3, None, None)),
            "does not match its checkpoint interval",
            id="wrong-delta",
        ),
    ],
)
def test_invalid_history_refused(history: tuple[Record, ...], message: str) -> None:
    with pytest.raises(MetricsError, match=message):
        validate_state(make_state(0, history=history))


_V1_WEEK = {"week_start": "2026-01-05", "week_end": "2026-01-11", "stars_total": 10, "new_stars": None, "downloads": 1}


def v1_payload(**changes: object) -> dict:
    """Build a one-week v1 payload with the given top-level changes."""
    return {"schema_version": 1, "repository": "o/r", "package": "p", "history": [_V1_WEEK]} | changes


def test_minimal_v1_payload_is_read() -> None:
    assert parse_state(wrap(json.dumps(v1_payload()))).history[0].stars == 10


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(v1_payload(extra=1), id="extra-key"),
        pytest.param(v1_payload(history={}), id="history-not-list"),
        pytest.param(v1_payload(history=[_V1_WEEK | {"extra": 1}]), id="extra-record-key"),
        pytest.param(v1_payload(history=[_V1_WEEK | {"week_start": "20260105"}]), id="date-without-dashes"),
    ],
)
def test_v1_payload_outside_source_schema_refused(payload: dict) -> None:
    with pytest.raises(UnreadablePriorFileError, match="the state payload is invalid"):
        parse_state(wrap(json.dumps(payload)))


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(json.dumps(v1_payload())[:-1] + ', "history": []}', id="second-history"),
        pytest.param(
            json.dumps(v1_payload()).replace('"downloads": 1', '"downloads": 9, "downloads": 1'), id="inside-record"
        ),
    ],
)
def test_v1_payload_with_repeated_key_refused(payload: str) -> None:
    with pytest.raises(UnreadablePriorFileError, match=r"payload is invalid \(ValueError\)"):
        parse_state(wrap(payload))


def test_file_above_largest_cap_refused_before_state_is_looked_for() -> None:
    with pytest.raises(UnreadablePriorFileError, match="the file is larger than"):
        parse_state("", MAX_V2_BYTES + 1)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        pytest.param(b"\xff", "cannot be read (UnicodeDecodeError)", id="not-utf8"),
        pytest.param(b"\xff" * (MAX_V2_BYTES + 1), "the file is larger than", id="too-large-to-load"),
    ],
)
def test_prior_file_that_cannot_be_loaded_refused(tmp_path: Path, content: bytes, message: str) -> None:
    path = tmp_path / "prior.svg"
    path.write_bytes(content)
    with pytest.raises(UnreadablePriorFileError, match=re.escape(message)):
        read_prior_state(path)


@mock.patch.object(Path, "stat", autospec=True, side_effect=PermissionError("denied"))
def test_prior_file_that_cannot_be_examined_refused(stat_mock: mock.Mock) -> None:
    with pytest.raises(UnreadablePriorFileError, match=r"cannot be read \(PermissionError\)"):
        read_prior_state(Path("prior.svg"))
