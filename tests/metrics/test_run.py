"""Behavior of one run through the public entry point, against the local fixture server."""

import json
from datetime import date
from unittest import mock

import defusedxml.ElementTree as ET
import pytest
from conftest import (
    DEPENDENTS_PATH,
    PACKAGE,
    REPO,
    REPO_ID,
    V1_WEEKS,
    Harness,
    Reply,
    adopt,
    dependents_page,
    github_payload,
    pypistats_payload,
    v1_svg,
)

from repo_stats.metrics import main
from repo_stats.metrics.common import Frequency, MetricsError
from repo_stats.metrics.render import Presentation, render_svg
from repo_stats.metrics.state import State

# 2026-11-18 is a Wednesday: the latest completed week is Mon 2026-11-09 to Sun 2026-11-15.
WEEK1 = date(2026, 11, 9)


def test_first_run_writes_baseline_and_reports_change(harness: Harness) -> None:
    harness.script_ok(stars=100)
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.outputs() == {"changed": "true", "path": "assets/repo-stats.svg", "week": "2026/46"}
    state = harness.state()
    (record,) = state.history
    assert (record.start, record.stars, record.new_stars, record.used_by) == (WEEK1, 100, None, 7)
    assert record.downloads == 70
    assert state.package_since == WEEK1
    assert (state.schema, state.repository_id) == (2, REPO_ID)


def test_identical_rerun_changes_nothing(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    harness.outputs()
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.outputs()["changed"] == "false"


def test_rerun_keeps_first_star_reading_and_refreshes_used_by(harness: Harness) -> None:
    harness.script_ok(stars=100, used_by="7")
    assert harness.run(f"--package={PACKAGE}") == 0
    harness.script_ok(stars=150, used_by="9")
    assert harness.run(f"--package={PACKAGE}") == 0
    (record,) = harness.state().history
    assert (record.stars, record.used_by) == (100, 9)


def test_next_period_adds_delta_and_gap_resets_baseline(harness: Harness) -> None:
    harness.script_ok(stars=100)
    assert harness.run(f"--package={PACKAGE}") == 0
    harness.script_ok(stars=130, downloads_to=date(2026, 11, 24))
    assert harness.run(f"--package={PACKAGE}", today="2026-11-25") == 0
    first, second = harness.state().history
    assert (second.start, second.new_stars, second.stars) == (date(2026, 11, 16), 30, 130)
    harness.script_ok(stars=160, downloads_to=date(2026, 12, 15))
    assert (
        harness.run(f"--package={PACKAGE}", today="2026-12-16") == 0
    )  # week of 12-07 recorded: one week (11-30) is missing
    third = harness.state().history[-1]
    assert third.start == date(2026, 12, 7)
    assert third.new_stars is None


def test_downloads_failure_stores_null_and_later_run_recovers(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", Reply(404, b"404"))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads is None
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads == 70


def test_failed_refresh_keeps_recorded_downloads(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", Reply(500, b"x"))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads == 70


def test_zero_days_inside_coverage_count_as_zero_and_trailing_day_stays_null(harness: Harness) -> None:
    harness.script_ok()
    skip = {date(2026, 11, 10), date(2026, 11, 11)}
    harness.server.reply(
        f"/api/packages/{PACKAGE}/overall", pypistats_payload(date(2026, 6, 1), date(2026, 11, 17), skip=skip)
    )
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads == 50
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", pypistats_payload(date(2026, 6, 1), date(2026, 11, 14)))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads == 50  # the response ends before the period: recorded value kept


def test_leading_edge_period_is_not_a_partial_sum(harness: Harness) -> None:
    harness.script_ok(downloads_from=date(2026, 11, 11))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.state().history[0].downloads is None


def test_used_by_retry_counts_exactly_two_requests(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(DEPENDENTS_PATH, Reply(503, b"x"), dependents_page("12"))
    assert harness.run() == 0
    assert harness.server.count(DEPENDENTS_PATH) == 2
    assert harness.state().history[0].used_by == 12
    harness.server.requests.clear()
    harness.server.reply(DEPENDENTS_PATH, Reply(503, b"x"))
    assert harness.run() == 0
    assert harness.server.count(DEPENDENTS_PATH) == 2
    assert harness.state().history[0].used_by == 12  # failed refresh keeps the recorded value


def test_stars_failure_fails_and_leaves_file_unchanged(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.outputs()
    before = harness.svg.read_bytes()
    harness.server.reply(f"/repos/{REPO}", Reply(500, b"x"))
    assert harness.run() == 1
    assert "request failed with HTTP 500" in capsys.readouterr().err
    assert harness.svg.read_bytes() == before
    assert harness.outputs() == {}


def test_no_package_draws_dash_and_stores_null(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    assert harness.state().history[0].downloads is None
    assert harness.server.count("/api/packages") == 0
    assert "- stars 100, downloads —, used by 7\n" in harness.summary()


def test_summary_groups_thousands_of_every_count(harness: Harness) -> None:
    harness.script_ok(stars=12_345, used_by="1,234")
    assert harness.run(f"--package={PACKAGE}") == 0
    assert "- stars 12,345, downloads 70, used by 1,234\n" in harness.summary()


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        pytest.param((), {"REPO_STATS_REPOSITORY": ""}, id="no-repository"),
        pytest.param(("--frequency=day", "--repository=a/b"), {}, id="fetch-inputs-ignored"),
    ],
)
def test_render_only_changes_color_without_any_request(
    harness: Harness, argv: tuple[str, ...], env: dict[str, str]
) -> None:
    harness.script_ok()
    assert harness.run() == 0
    before = harness.state()
    harness.server.requests.clear()
    assert harness.run("--render-only", '--colors={"stars": "#112233"}', *argv, **env) == 0
    assert harness.server.requests == []
    assert "#112233" in harness.read_svg()
    assert harness.state() == before


@pytest.mark.parametrize(
    ("frequency", "today", "week"),
    [
        pytest.param("week", "2026-11-16", "2026/46", id="monday-after-period"),
        pytest.param("week", "2027-01-05", "2026/53", id="iso-year-differs-from-calendar-year"),
        pytest.param("week", "2026-01-14", "2026/02", id="one-digit-week"),
        pytest.param("month", "2026-11-18", "2026/44", id="week-of-last-day-of-month"),
    ],
)
def test_week_output_names_iso_week_of_period_end(harness: Harness, frequency: str, today: str, week: str) -> None:
    """The ``week`` output is the ISO week in which the recorded period ended, with the year of that week."""
    harness.script_ok()
    assert harness.run(f"--frequency={frequency}", today=today) == 0
    assert harness.outputs()["week"] == week


def test_render_only_reports_stored_week(harness: Harness) -> None:
    """A render-only run a month later still names the week in the file, because it records nothing new."""
    harness.script_ok()
    assert harness.run(today="2026-11-18") == 0
    harness.outputs()
    assert harness.run("--render-only", today="2026-12-16") == 0
    assert harness.outputs()["week"] == "2026/46"


def test_render_only_without_recorded_period_reports_empty_week(harness: Harness) -> None:
    """A file with an empty history names no week, and the run still succeeds."""
    state = State(2, Frequency.WEEK, REPO_ID, REPO, None, None, ())
    harness.write_svg(render_svg(state, Presentation()))
    assert harness.run("--render-only") == 0
    assert harness.outputs()["week"] == ""


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        pytest.param(("--render-only", "--reset"), "cannot be combined", id="render-only-with-reset"),
        pytest.param(
            ("--periods=5", "--history-limit=3"), "greater than history-limit", id="periods-above-history-limit"
        ),
    ],
)
def test_unusable_argument_combinations_leave_file_untouched(
    harness: Harness, capsys: pytest.CaptureFixture[str], argv: tuple[str, ...], message: str
) -> None:
    harness.script_ok()
    assert harness.run() == 0
    before = harness.svg.read_bytes()
    harness.server.requests.clear()
    assert harness.run(*argv) == 1
    assert message in capsys.readouterr().err
    assert harness.svg.read_bytes() == before
    assert harness.server.requests == []


def test_render_only_without_prior_file_fails_without_writing(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    assert harness.run("--render-only") == 1
    assert "nothing to render" in capsys.readouterr().err
    assert not harness.svg.exists()


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        pytest.param(
            f"/api/packages/{PACKAGE}/overall", '{"x":' + "1" * 5000 + "}", "downloads", id="downloads-huge-integer"
        ),
        pytest.param(f"/api/packages/{PACKAGE}/overall", "[" * 100_000, "downloads", id="downloads-deep-nesting"),
        pytest.param(DEPENDENTS_PATH, dependents_page("1" * 5000).body, "used_by", id="used-by-huge-count"),
    ],
)
def test_undecodable_optional_payload_stores_null(harness: Harness, path: str, body: str, field: str) -> None:
    harness.script_ok()
    harness.server.reply(path, Reply(body=body))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert getattr(harness.state().history[-1], field) is None


def test_unpublished_period_warns_with_cause(harness: Harness) -> None:
    harness.script_ok(downloads_to=date(2026, 11, 14))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert "stay null: PyPI Stats has published days only up to 2026-11-14" in harness.summary()


def test_frequency_change_refuses_and_reset_discards(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run() == 0
    before = harness.svg.read_bytes()
    assert harness.run("--frequency=month") == 1
    assert "frequency changed from week to month" in capsys.readouterr().err
    assert harness.svg.read_bytes() == before
    assert harness.run("--frequency=month", "--reset") == 0
    assert harness.state().frequency.value == "month"


def test_reset_on_matching_series_keeps_history(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.script_ok(downloads_to=date(2026, 11, 24))
    assert harness.run(today="2026-11-25") == 0
    assert harness.run("--reset", today="2026-11-25") == 0
    assert len(harness.state().history) == 2


def test_repository_rename_keeps_history_by_id(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.server.reply(f"/repos/{REPO}", github_payload(120, name="acme/gadget"))
    harness.server.reply("/acme/gadget/network/dependents", dependents_page("7", "/acme/gadget/network/dependents"))
    assert harness.run(today="2026-11-25") == 0
    state = harness.state()
    assert state.repository == "acme/gadget"
    assert [r.stars for r in state.history] == [100, 120]  # the week recorded under the old name is still there


def test_different_repository_id_refuses(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run() == 0
    harness.server.reply(f"/repos/{REPO}", github_payload(5, repo_id=999))
    assert harness.run() == 1
    assert "the repository is a different one" in capsys.readouterr().err


def created_payload(created_at: str | None) -> Reply:
    """Build a GitHub REST reply of the requested repository that carries (or omits) ``created_at``."""
    body = {"id": REPO_ID, "full_name": REPO, "stargazers_count": 100}
    if created_at is not None:
        body["created_at"] = created_at
    return Reply(body=json.dumps(body))


# The v1 history starts with the week 2026-10-19..2026-10-25.
@pytest.mark.parametrize(
    "created_at",
    [
        pytest.param("2020-03-04T05:06:07Z", id="old-repository"),
        pytest.param("2026-10-25T23:59:59Z", id="created-in-first-period"),
        pytest.param("2026-11-01T23:59:59Z", id="created-week-after-first-period"),
        pytest.param(None, id="no-created-at"),
    ],
)
def test_v1_history_is_adopted_when_repository_could_have_written_it(harness: Harness, created_at: str | None) -> None:
    harness.script_ok()
    harness.server.reply(f"/repos/{REPO}", created_payload(created_at))
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS)) == 0
    assert len(harness.state().history) == len(V1_WEEKS) + 1


def test_v1_history_of_a_recreated_repository_is_refused_and_reset_replaces_it(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(f"/repos/{REPO}", created_payload("2026-11-02T00:00:00Z"))  # 8 days after that period ended
    before = v1_svg(REPO, PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    assert harness.read_svg() == before  # refused without reset, file untouched
    assert adopt(harness, before, "--reset") == 0
    state = harness.state()
    assert (state.schema, state.repository_id, len(state.history)) == (2, REPO_ID, 1)
    assert "was created on 2026-11-02, more than a week after the first stored period ended" in harness.summary()


def test_package_added_later_recovers_from_package_since_only(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0  # week 11-09 without package
    harness.script_ok(downloads_to=date(2026, 11, 24))
    assert harness.run(f"--package={PACKAGE}", today="2026-11-25") == 0
    first, second = harness.state().history
    assert first.downloads is None
    assert second.downloads == 70
    assert harness.state().package_since == date(2026, 11, 16)


def test_package_name_normalized(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run("--package=Acme_Widget") == 0
    assert harness.state().package == PACKAGE
    assert harness.run("--package=acme.widget") == 0


def test_package_change_with_downloads_refuses(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.run("--package=other") == 1
    assert harness.run() == 1
    assert capsys.readouterr().err.count("package changed while recorded periods have downloads") == 2


def test_package_typo_without_downloads_can_be_fixed(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run("--package=typo") == 0  # 404 from the fixture: downloads stay null
    assert harness.state().history[0].downloads is None
    assert harness.run(f"--package={PACKAGE}") == 0
    state = harness.state()
    assert state.package == PACKAGE
    assert state.history[0].downloads == 70


def test_retention_drops_oldest_and_reports_it(harness: Harness) -> None:
    for today, stars in (("2026-11-18", 1), ("2026-11-25", 2), ("2026-12-02", 3)):
        harness.script_ok(stars=stars, downloads_to=date(2026, 12, 1))
        assert harness.run("--history-limit=2", today=today) == 0
    state = harness.state()
    assert [r.start for r in state.history] == [date(2026, 11, 16), date(2026, 11, 23)]
    assert "retention dropped 1" in harness.summary()


@mock.patch("repo_stats.metrics.run.update_state", autospec=True)  # keeps the real github.com out of reach
def test_platform_check_refuses_other_api(
    update_mock: mock.Mock, harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    assert harness.run(GITHUB_API_URL="https://ghe.example/api/v3", REPO_STATS_TEST_GITHUB_API_URL="") == 1
    assert "only github.com is supported" in capsys.readouterr().err
    update_mock.assert_not_called()


def test_loopback_api_override_skips_platform_check(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(GITHUB_API_URL="https://ghe.example/api/v3") == 0


@pytest.mark.parametrize("url", ["http://example.com:80", "http://localhost:9", "http://127.0.0.1", "http://0.0.0.0:9"])
def test_non_loopback_and_localhost_overrides_fail_before_any_request(
    harness: Harness, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    assert harness.run(REPO_STATS_TEST_PYPISTATS_URL=url) == 1
    assert "REPO_STATS_TEST_PYPISTATS_URL must be http(s)://127.0.0.1:PORT" in capsys.readouterr().err
    assert harness.server.requests == []


def test_failed_step_output_append_leaves_prior_svg(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run() == 0
    before = harness.svg.read_bytes()
    failure = MetricsError("could not write the step outputs")
    with mock.patch("repo_stats.metrics.run.set_outputs", autospec=True, side_effect=failure):
        assert harness.run("--render-only", '--colors={"stars": "#112233"}') == 1
    assert "could not write the step outputs" in capsys.readouterr().err
    assert harness.svg.read_bytes() == before
    assert list(harness.svg.parent.iterdir()) == [harness.svg]  # no temporary file is left behind


def test_token_sent_as_opaque_header_value(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(REPO_STATS_TOKEN="$(id)") == 0
    headers = next(h for path, h in harness.server.requests if path.startswith("/repos/"))
    assert headers["authorization"] == "Bearer $(id)"


def test_outputs_unset_print_to_stderr_and_use_cwd(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.script_ok()
    monkeypatch.chdir(harness.workspace)
    env = harness.env()
    for name in ("GITHUB_WORKSPACE", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        env.pop(name)

    assert main(["--today", "2026-11-18"], env) == 0
    assert "output changed=true" in capsys.readouterr().err
    assert harness.svg.exists()


def test_state_json_is_valid_json_in_metadata(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    root = ET.fromstring(harness.read_svg())
    metadata = next(e for e in root if e.tag.endswith("metadata"))
    assert json.loads(metadata.text)["schema_version"] == 2


def test_period_older_than_latest_recorded_refused(harness: Harness, capsys: pytest.CaptureFixture[str]) -> None:
    harness.script_ok()
    assert harness.run(today="2026-11-25") == 0
    before = harness.svg.read_bytes()
    assert harness.run(today="2026-11-18") == 1
    assert "is older than the latest recorded" in capsys.readouterr().err
    assert harness.svg.read_bytes() == before
