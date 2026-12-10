"""Behavior of one run through the public entry point, against the local fixture server."""

import json
import xml.etree.ElementTree as ET
from datetime import date

import pytest
from conftest import (
    DEPENDENTS_PATH,
    PACKAGE,
    REPO,
    REPO_ID,
    Harness,
    Reply,
    dependents_page,
    github_payload,
    pypistats_payload,
)
from test_state import V1_WEEKS, adopt, v1_svg

from repo_stats.metrics.state import parse_state

# 2026-11-18 is a Wednesday: the latest completed week is Mon 2026-11-09 to Sun 2026-11-15.
WEEK1 = date(2026, 11, 9)


def state_of(harness: Harness):
    """Parse the written SVG as XML (it must be well-formed) and return its state."""
    text = harness.svg.read_text(encoding="utf-8")
    ET.fromstring(text)
    return parse_state(text)


def test_first_run_writes_baseline_and_reports_change(harness: Harness) -> None:
    harness.script_ok(stars=100)
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.outputs() == {"changed": "true", "path": "assets/repo-stats.svg"}
    state = state_of(harness)
    (record,) = state.history
    assert (record.start, record.stars, record.new_stars, record.used_by) == (WEEK1, 100, None, 7)
    assert record.downloads == 70
    assert state.package_since == WEEK1
    assert state.repository_id == 4242


def test_identical_rerun_changes_nothing(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    harness.outputs()
    assert harness.run(f"--package={PACKAGE}") == 0
    assert harness.outputs()["changed"] == "false"


def test_rerun_keeps_first_star_reading_and_refreshes_used_by(harness: Harness) -> None:
    harness.script_ok(stars=100, used_by="7")
    harness.run(f"--package={PACKAGE}")
    harness.script_ok(stars=150, used_by="9")
    harness.run(f"--package={PACKAGE}")
    (record,) = state_of(harness).history
    assert (record.stars, record.used_by) == (100, 9)


def test_next_period_adds_delta_and_gap_resets_baseline(harness: Harness) -> None:
    harness.script_ok(stars=100)
    harness.run(f"--package={PACKAGE}")
    harness.script_ok(stars=130, downloads_to=date(2026, 11, 24))
    harness.run(f"--package={PACKAGE}", today="2026-11-25")
    first, second = state_of(harness).history
    assert (second.start, second.new_stars, second.stars) == (date(2026, 11, 16), 30, 130)
    harness.script_ok(stars=160, downloads_to=date(2026, 12, 15))
    harness.run(f"--package={PACKAGE}", today="2026-12-16")  # week of 12-07 recorded: one week (11-30) is missing
    third = state_of(harness).history[-1]
    assert third.start == date(2026, 12, 7)
    assert third.new_stars is None


def test_downloads_failure_stores_null_and_later_run_recovers(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", Reply(404, b"404"))
    assert harness.run(f"--package={PACKAGE}") == 0
    assert state_of(harness).history[0].downloads is None
    harness.script_ok()
    harness.run(f"--package={PACKAGE}")
    assert state_of(harness).history[0].downloads == 70


def test_failed_refresh_keeps_recorded_downloads(harness: Harness) -> None:
    harness.script_ok()
    harness.run(f"--package={PACKAGE}")
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", Reply(500, b"x"))
    harness.run(f"--package={PACKAGE}")
    assert state_of(harness).history[0].downloads == 70


def test_zero_days_inside_coverage_count_as_zero_and_trailing_day_stays_null(harness: Harness) -> None:
    harness.script_ok()
    skip = {date(2026, 11, 10), date(2026, 11, 11)}
    harness.server.reply(
        f"/api/packages/{PACKAGE}/overall", pypistats_payload(date(2026, 6, 1), date(2026, 11, 17), skip=skip)
    )
    harness.run(f"--package={PACKAGE}")
    assert state_of(harness).history[0].downloads == 50
    harness.server.reply(f"/api/packages/{PACKAGE}/overall", pypistats_payload(date(2026, 6, 1), date(2026, 11, 14)))
    harness.run(f"--package={PACKAGE}")
    assert state_of(harness).history[0].downloads == 50  # the response ends before the period: recorded value kept


def test_leading_edge_period_is_not_a_partial_sum(harness: Harness) -> None:
    harness.script_ok(downloads_from=date(2026, 11, 11))
    harness.run(f"--package={PACKAGE}")
    assert state_of(harness).history[0].downloads is None


def test_used_by_retry_counts_exactly_two_requests(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(DEPENDENTS_PATH, Reply(503, b"x"), dependents_page("12"))
    harness.run()
    assert harness.server.count(DEPENDENTS_PATH) == 2
    assert state_of(harness).history[0].used_by == 12
    harness.server.requests.clear()
    harness.server.reply(DEPENDENTS_PATH, Reply(503, b"x"))
    harness.run(today="2026-11-18")
    assert harness.server.count(DEPENDENTS_PATH) == 2
    assert state_of(harness).history[0].used_by == 12  # failed refresh keeps the recorded value


def test_stars_failure_fails_and_leaves_file_unchanged(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    harness.outputs()
    before = harness.svg.read_bytes()
    harness.server.reply(f"/repos/{REPO}", Reply(500, b"x"))
    assert harness.run() == 1
    assert harness.svg.read_bytes() == before
    assert harness.outputs() == {}


def test_no_package_draws_dash_and_stores_null(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run() == 0
    assert state_of(harness).history[0].downloads is None
    assert harness.server.count("/api/packages") == 0
    assert "- stars 100, downloads —, used by 7\n" in (harness.workspace / "_summary.md").read_text(encoding="utf-8")


def test_summary_groups_thousands_of_every_count(harness: Harness) -> None:
    harness.script_ok(stars=12_345, used_by="1,234")
    assert harness.run(f"--package={PACKAGE}") == 0
    summary = (harness.workspace / "_summary.md").read_text(encoding="utf-8")
    assert "- stars 12,345, downloads 70, used by 1,234\n" in summary


def test_render_only_changes_color_without_any_request(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    before = state_of(harness)
    harness.server.requests.clear()
    assert harness.run("--render-only", "--stars-color=#112233", "--frequency=day", "--repository=a/b") == 0
    assert harness.server.requests == []
    assert "#112233" in harness.svg.read_text(encoding="utf-8")
    assert state_of(harness) == before


def test_render_only_without_prior_file_fails(harness: Harness) -> None:
    assert harness.run("--render-only") == 1
    assert not harness.svg.exists()


def test_reset_with_render_only_rejected(harness: Harness) -> None:
    assert harness.run("--render-only", "--reset") == 1


def test_frequency_change_refuses_and_reset_discards(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    before = harness.svg.read_bytes()
    assert harness.run("--frequency=month") == 1
    assert harness.svg.read_bytes() == before
    assert harness.run("--frequency=month", "--reset") == 0
    assert state_of(harness).frequency.value == "month"


def test_reset_on_matching_series_keeps_history(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    harness.script_ok(downloads_to=date(2026, 11, 24))
    harness.run(today="2026-11-25")
    harness.script_ok(downloads_to=date(2026, 11, 24))
    assert harness.run("--reset", today="2026-11-25") == 0
    assert len(state_of(harness).history) == 2


def test_repository_rename_keeps_history_by_id(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    harness.server.reply(f"/repos/{REPO}", github_payload(120, name="acme/gadget"))
    harness.server.reply("/acme/gadget/network/dependents", dependents_page("7", "/acme/gadget/network/dependents"))
    assert harness.run() == 0
    state = state_of(harness)
    assert state.repository == "acme/gadget"
    assert len(state.history) == 1


def test_different_repository_id_refuses(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    harness.server.reply(f"/repos/{REPO}", github_payload(5, repo_id=999))
    assert harness.run() == 1


def created_payload(created_at: str | None) -> Reply:
    """Build a GitHub REST reply of the requested repository that carries (or omits) ``created_at``."""
    body = {"id": REPO_ID, "full_name": REPO, "stargazers_count": 100}
    if created_at is not None:
        body["created_at"] = created_at
    return Reply(body=json.dumps(body))


# The v1 history starts with the week 2026-10-19..2026-10-25.
@pytest.mark.parametrize(
    "created_at",
    ["2020-03-04T05:06:07Z", "2026-10-25T23:59:59Z", None],
    ids=["old-repository", "created-in-first-period", "no-created-at"],
)
def test_v1_history_is_adopted_when_repository_predates_its_first_period_end(
    harness: Harness, created_at: str | None
) -> None:
    harness.script_ok()
    harness.server.reply(f"/repos/{REPO}", created_payload(created_at))
    assert adopt(harness, v1_svg(REPO, PACKAGE, V1_WEEKS)) == 0
    assert len(state_of(harness).history) == len(V1_WEEKS) + 1


def test_v1_history_of_a_recreated_repository_is_refused_and_reset_replaces_it(harness: Harness) -> None:
    harness.script_ok()
    harness.server.reply(f"/repos/{REPO}", created_payload("2026-10-26T00:00:00Z"))  # after the first period ended
    before = v1_svg(REPO, PACKAGE, V1_WEEKS)
    assert adopt(harness, before) == 1
    assert harness.svg.read_text(encoding="utf-8") == before  # refused without reset, file untouched
    assert adopt(harness, before, "--reset") == 0
    state = state_of(harness)
    assert (state.schema, state.repository_id, len(state.history)) == (2, REPO_ID, 1)
    assert "was created on 2026-10-26, after the first stored period ended" in (
        harness.workspace / "_summary.md"
    ).read_text(encoding="utf-8")


def test_package_added_later_recovers_from_package_since_only(harness: Harness) -> None:
    harness.script_ok()
    harness.run()  # week 11-09 without package
    harness.script_ok(downloads_to=date(2026, 11, 24))
    harness.run(f"--package={PACKAGE}", today="2026-11-25")
    first, second = state_of(harness).history
    assert first.downloads is None
    assert second.downloads == 70
    assert state_of(harness).package_since == date(2026, 11, 16)


def test_package_name_normalized(harness: Harness) -> None:
    harness.script_ok()
    harness.run("--package=Acme_Widget")
    assert state_of(harness).package == PACKAGE
    assert harness.run("--package=acme.widget") == 0


def test_package_change_with_downloads_refuses(harness: Harness) -> None:
    harness.script_ok()
    harness.run(f"--package={PACKAGE}")
    assert harness.run("--package=other") == 1
    assert harness.run() == 1


def test_package_typo_without_downloads_can_be_fixed(harness: Harness) -> None:
    harness.script_ok()
    harness.run("--package=typo")  # 404 from the fixture: downloads stay null
    assert state_of(harness).history[0].downloads is None
    assert harness.run(f"--package={PACKAGE}") == 0
    state = state_of(harness)
    assert state.package == PACKAGE
    assert state.history[0].downloads == 70


def test_retention_drops_oldest_and_reports_it(harness: Harness) -> None:
    harness.script_ok()
    for today, stars in (("2026-11-18", 1), ("2026-11-25", 2), ("2026-12-02", 3)):
        harness.script_ok(stars=stars, downloads_to=date(2026, 12, 1))
        assert harness.run("--history-limit=2", today=today) == 0
    state = state_of(harness)
    assert [r.start for r in state.history] == [date(2026, 11, 16), date(2026, 11, 23)]
    assert "retention dropped 1" in (harness.workspace / "_summary.md").read_text(encoding="utf-8")


def test_periods_greater_than_history_limit_rejected(harness: Harness) -> None:
    assert harness.run("--periods=5", "--history-limit=3") == 1


def test_platform_check_refuses_other_api_unless_loopback_override(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(GITHUB_API_URL="https://ghe.example/api/v3", REPO_STATS_TEST_GITHUB_API_URL="") == 1
    assert harness.run(GITHUB_API_URL="https://ghe.example/api/v3") == 0
    assert harness.run(GITHUB_API_URL="https://ghe.example/api/v3", REPO_STATS_TEST_GITHUB_API_URL="") == 1


def test_non_loopback_and_localhost_overrides_fail_before_any_request(harness: Harness) -> None:
    for value in ("http://example.com:80", "http://localhost:9", "http://127.0.0.1", "http://0.0.0.0:9"):
        assert harness.run(REPO_STATS_TEST_PYPISTATS_URL=value) == 1
    assert harness.server.requests == []


def test_token_sent_as_opaque_header_value(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(REPO_STATS_TOKEN="$(id)") == 0
    headers = next(h for path, h in harness.server.requests if path.startswith("/repos/"))
    assert headers["authorization"] == "Bearer $(id)"


def test_outputs_unset_print_to_stderr_and_use_cwd(harness: Harness, monkeypatch, capsys) -> None:
    harness.script_ok()
    monkeypatch.chdir(harness.workspace)
    env = harness.env()
    for name in ("GITHUB_WORKSPACE", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        env.pop(name)
    from repo_stats.metrics import main

    assert main(["--today", "2026-11-18"], env) == 0
    assert "output changed=true" in capsys.readouterr().err
    assert harness.svg.exists()


def test_state_json_is_valid_json_in_metadata(harness: Harness) -> None:
    harness.script_ok()
    harness.run()
    root = ET.fromstring(harness.svg.read_text(encoding="utf-8"))
    metadata = next(e for e in root if e.tag.endswith("metadata"))
    assert json.loads(metadata.text)["schema_version"] == 2
