"""Upstream readers and the request helper: parsing, validation, redirect and proxy safety."""

import contextlib
import json
import urllib.request
from collections.abc import Iterator
from datetime import date
from unittest import mock

import pytest
from conftest import (
    DEPENDENTS_PATH,
    PACKAGE,
    REPO,
    V1_WEEKS,
    FixtureServer,
    Harness,
    Reply,
    adopt,
    github_payload,
    pypistats_payload,
    v1_svg,
)

from repo_stats.metrics.common import MAX_NUMBER, MetricsError
from repo_stats.metrics.sources import (
    Endpoints,
    HttpStatusError,
    Requester,
    fetch_daily_downloads,
    fetch_repository,
    fetch_used_by,
    parse_used_by,
    resolve_endpoints,
)


@pytest.fixture
def other() -> Iterator[FixtureServer]:
    """A second server, standing for a foreign origin."""
    instance = FixtureServer()
    yield instance
    instance.close()


def endpoints(server: FixtureServer) -> Endpoints:
    """Endpoints that all point at one fixture server."""
    return resolve_endpoints(
        {
            "REPO_STATS_TEST_GITHUB_API_URL": server.url,
            "REPO_STATS_TEST_PYPISTATS_URL": server.url,
            "REPO_STATS_TEST_DEPENDENTS_URL": server.url,
        }
    )


@pytest.mark.parametrize(
    ("label", "expected"),
    [("1,209 Repositories", 1209), ("7 Repository", 7), ("12 Repositories", 12), ("1,000,000 Repositories", 1_000_000)],
)
def test_used_by_label_forms(label: str, expected: int) -> None:
    html = f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY"><svg></svg> {label}</a>'
    assert parse_used_by(html, DEPENDENTS_PATH) == expected


@pytest.mark.parametrize(
    "html",
    [
        "",
        "<p>12 Repositories</p>",
        f'<a href="{DEPENDENTS_PATH}?dependent_type=PACKAGE">12 Repositories</a>',
        (
            f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">12 Repositories</a>'
            f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">13 Repositories</a>'
        ),
        '<a href="/other/x/network/dependents?dependent_type=REPOSITORY">12 Repositories</a>',
        f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">many Repositories</a>',
    ],
)
def test_used_by_strict_single_label(html: str) -> None:
    with pytest.raises(MetricsError, match="no repository count or conflicting counts"):
        parse_used_by(html, DEPENDENTS_PATH)


@pytest.mark.parametrize("created_at", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:00:00-02:00", "soon", 7])
def test_unusable_creation_timestamp_rejected(server: FixtureServer, created_at: object) -> None:
    body = {"id": 1, "full_name": REPO, "stargazers_count": 1, "created_at": created_at}
    server.reply(f"/repos/{REPO}", Reply(body=json.dumps(body)))
    with pytest.raises(MetricsError, match="created_at is not a timestamp"):
        fetch_repository(Requester(direct=True), endpoints(server), REPO, None)


def test_repository_payload_is_read(server: FixtureServer) -> None:
    server.reply(f"/repos/{REPO}", github_payload(5))
    info = fetch_repository(Requester(direct=True), endpoints(server), REPO, None)
    assert (info.id, info.full_name, info.stars) == (4242, REPO, 5)


_STARS = "stars must be an integer"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        pytest.param({"id": 0, "full_name": REPO, "stargazers_count": 1}, "no repository id", id="zero-id"),
        pytest.param({"id": 1, "full_name": "bad name", "stargazers_count": 1}, "owner/name", id="bad-name"),
        pytest.param({"id": 1, "full_name": REPO, "stargazers_count": True}, _STARS, id="bool-stars"),
        pytest.param({"id": 1, "full_name": REPO, "stargazers_count": -1}, _STARS, id="negative-stars"),
        pytest.param({"id": 1, "full_name": REPO, "stargazers_count": MAX_NUMBER + 1}, _STARS, id="stars-above-bound"),
        pytest.param({"id": 1, "full_name": REPO}, _STARS, id="no-stars"),
        pytest.param([1], "is not an object", id="not-an-object"),
    ],
)
def test_invalid_repository_payload_rejected(server: FixtureServer, body: object, message: str) -> None:
    server.reply(f"/repos/{REPO}", Reply(body=json.dumps(body)))
    with pytest.raises(MetricsError, match=message):
        fetch_repository(Requester(direct=True), endpoints(server), REPO, None)


def rows(*items: dict, package: str = PACKAGE, kind: str = "overall_downloads") -> Reply:
    """Build a PyPI Stats reply from raw rows."""
    return Reply(body=json.dumps({"package": package, "type": kind, "data": list(items)}))


def row(day: str = "2026-11-01", downloads: object = 1, category: str = "without_mirrors") -> dict:
    """Build one raw row."""
    return {"category": category, "date": day, "downloads": downloads}


_ROW = "invalid download row"


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        pytest.param(rows(row(), row()), "duplicate data", id="duplicate-day"),
        pytest.param(rows(row(category="with_mirrors")), _ROW, id="with-mirrors"),
        pytest.param(rows(row(downloads=True)), _ROW, id="bool-downloads"),
        pytest.param(rows(row(downloads=-1)), _ROW, id="negative-downloads"),
        pytest.param(rows(row(downloads=MAX_NUMBER + 1)), _ROW, id="downloads-above-bound"),
        pytest.param(rows(row(day="not-a-date")), _ROW, id="bad-date"),
        pytest.param(rows(row(), package="someone-else"), "does not match", id="other-package"),
        pytest.param(rows(row(), kind="recent_downloads"), "not an overall downloads report", id="other-type"),
        pytest.param(
            Reply(body=json.dumps({"package": PACKAGE, "type": "overall_downloads", "data": "x"})),
            "no daily data",
            id="data-not-list",
        ),
        pytest.param(Reply(404, rows(row()).body), "HTTP 404", id="not-found"),  # a valid body: only the status fails
        pytest.param(Reply(body="404"), "is not an object", id="body-not-object"),
    ],
)
def test_pypistats_invalid_payloads_rejected(server: FixtureServer, reply: Reply, message: str) -> None:
    server.reply(f"/api/packages/{PACKAGE}/overall", reply)
    with pytest.raises(MetricsError, match=message):
        fetch_daily_downloads(Requester(direct=True), endpoints(server), PACKAGE)


def test_pypistats_valid_rows_keep_zero_gap_semantics(server: FixtureServer) -> None:
    server.reply(
        f"/api/packages/{PACKAGE}/overall",
        pypistats_payload(date(2026, 11, 1), date(2026, 11, 7), skip={date(2026, 11, 3)}),
    )
    data = fetch_daily_downloads(Requester(direct=True), endpoints(server), PACKAGE)
    assert data.total(date(2026, 11, 1), date(2026, 11, 7)) == 60
    assert data.total(date(2026, 11, 1), date(2026, 11, 8)) is None
    assert data.total(date(2026, 10, 31), date(2026, 11, 7)) is None


@mock.patch("repo_stats.metrics.sources.MAX_RESPONSE_BYTES", 100)
@mock.patch.object(urllib.request.OpenerDirector, "open", autospec=True)
def test_response_is_not_read_past_size_cap(open_mock: mock.Mock) -> None:
    read = open_mock.return_value.__enter__.return_value.read
    read.return_value = b"x" * 101
    with pytest.raises(MetricsError, match="exceeds"):
        Requester(direct=True).get("http://127.0.0.1/big", {})
    read.assert_called_once_with(101)  # one byte past the cap shows it was passed; the rest is never loaded


@pytest.mark.parametrize(
    ("broken", "warning"),
    [
        pytest.param("parse_used_by", "Used by unavailable: the GitHub dependents page", id="used-by"),
        pytest.param("DailyDownloads", "downloads unavailable: the PyPI Stats report", id="downloads"),
    ],
)
def test_any_error_reading_optional_metric_is_a_warning(harness: Harness, broken: str, warning: str) -> None:
    harness.script_ok()
    with mock.patch(f"repo_stats.metrics.sources.{broken}", autospec=True, side_effect=RuntimeError):
        assert harness.run(f"--package={PACKAGE}") == 0
    assert f"{warning} could not be read (RuntimeError)" in harness.summary()
    assert harness.state().history[0].stars is not None


def test_huge_character_reference_on_dependents_page_is_a_warning(harness: Harness) -> None:
    harness.script_ok()
    link = f'<a href="/{REPO}/network/dependents?dependent_type=REPOSITORY">&#{"1" * 4301}; 5 Repositories</a>'
    harness.server.reply(DEPENDENTS_PATH, Reply(body=link))
    assert harness.run() == 0
    assert "Used by unavailable" in harness.summary()
    assert harness.state().history[0].used_by is None


# ---- redirects -----------------------------------------------------------------------------------------------------


def test_cross_origin_redirect_is_refused_and_token_never_reaches_it(
    server: FixtureServer, other: FixtureServer
) -> None:
    server.reply("/r", Reply(302, b"", {"Location": f"{other.url}/steal"}))
    other.reply("/steal", Reply(body="x"))
    with pytest.raises(MetricsError, match="another origin"):
        Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
    assert other.requests == []


@pytest.mark.parametrize(
    "location", ["http://[::1]:{port}/x", "https://127.0.0.1:{port}/x", "http://127.0.0.2:{port}/x"]
)
def test_same_port_other_loopback_host_and_other_scheme_are_other_origins(server: FixtureServer, location: str) -> None:
    server.reply("/r", Reply(302, b"", {"Location": location.format(port=server.httpd.server_address[1])}))
    with pytest.raises(MetricsError, match="another origin"):
        Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
    assert [path for path, _ in server.requests] == ["/r"]


def test_same_origin_redirect_is_followed_with_a_fresh_token_per_hop(server: FixtureServer) -> None:
    server.reply("/old", Reply(301, b"", {"Location": "/repositories/1"}))
    server.reply("/repositories/1", Reply(body="done"))
    assert Requester(direct=True).get(f"{server.url}/old", {}, token="secret") == b"done"
    assert [h.get("authorization") for _, h in server.requests] == ["Bearer secret", "Bearer secret"]


def script_chain(server: FixtureServer, redirects: int) -> None:
    """Script ``/h0`` to redirect ``redirects`` times before it answers."""
    for step in range(redirects):
        server.reply(f"/h{step}", Reply(302, b"", {"Location": f"/h{step + 1}"}))
    server.reply(f"/h{redirects}", Reply(body="done"))


def test_redirect_chain_at_hop_limit_is_followed(server: FixtureServer) -> None:
    script_chain(server, 5)  # the limit is part of the contract, so it is written here, not imported
    assert Requester(direct=True).get(f"{server.url}/h0", {}) == b"done"
    assert [path for path, _ in server.requests] == [f"/h{step}" for step in range(6)]


def test_redirect_chain_above_hop_limit_fails(server: FixtureServer) -> None:
    script_chain(server, 6)
    with pytest.raises(MetricsError, match="too many redirects"):
        Requester(direct=True).get(f"{server.url}/h0", {})
    assert [path for path, _ in server.requests] == [f"/h{step}" for step in range(6)]


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(Reply(301), id="301-no-location"),
        pytest.param(Reply(302), id="302-no-location"),
        pytest.param(Reply(303), id="303-no-location"),
        pytest.param(Reply(307), id="307-no-location"),
        pytest.param(Reply(308), id="308-no-location"),
        pytest.param(Reply(302, headers={"Location": ""}), id="302-empty-location"),
        pytest.param(Reply(300, headers={"Location": "/elsewhere"}), id="300-is-not-followed"),
        pytest.param(Reply(429, b"slow down"), id="429"),
    ],
)
def test_unfollowed_status_is_reported_with_its_code(server: FixtureServer, reply: Reply) -> None:
    server.reply("/r", reply)
    with pytest.raises(HttpStatusError) as caught:
        Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
    assert caught.value.code == reply.status
    assert [path for path, _ in server.requests] == ["/r"]


@pytest.mark.parametrize(
    ("location", "cause"),
    [
        # `urllib` parses an unclosed bracket itself, before the redirect reaches the requester
        pytest.param("http://[::1/x", r"request failed \(ValueError\)", id="unclosed-bracket"),
        pytest.param("http://127.0.0.1:notaport/x", "redirect to an invalid URL", id="port-not-a-number"),
        pytest.param("http://127.0.0.1:99999/x", "redirect to an invalid URL", id="port-out-of-range"),
    ],
)
def test_malformed_redirect_location_raises_metrics_error(server: FixtureServer, location: str, cause: str) -> None:
    server.reply("/r", Reply(302, b"", {"Location": location}))
    with pytest.raises(MetricsError, match=cause):
        Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
    assert [path for path, _ in server.requests] == ["/r"]


def test_rename_lookup_redirect_to_other_origin_fails_the_run(
    harness: Harness, other: FixtureServer, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", Reply(301, b"", {"Location": f"{other.url}/repos/x"}))
    assert adopt(harness, v1_svg("acme/old", PACKAGE, V1_WEEKS)) == 1
    assert "redirect to another origin refused" in capsys.readouterr().err
    assert harness.server.count("/repos/acme/old") == 1
    assert other.requests == []


def test_initial_repository_request_redirect_to_other_origin_fails_the_run(
    harness: Harness, other: FixtureServer, capsys: pytest.CaptureFixture[str]
) -> None:
    harness.server.reply(f"/repos/{REPO}", Reply(301, b"", {"Location": f"{other.url}/repos/x"}))
    assert harness.run() == 1
    assert "redirect to another origin refused" in capsys.readouterr().err
    assert harness.server.count(f"/repos/{REPO}") == 1
    assert other.requests == []


# ---- proxy ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def proxy(server: FixtureServer, monkeypatch: pytest.MonkeyPatch) -> Iterator[FixtureServer]:
    """A server standing for an HTTP proxy named by ``HTTP_PROXY``."""
    capture = FixtureServer()
    monkeypatch.setenv("HTTP_PROXY", capture.url)
    monkeypatch.setenv("http_proxy", capture.url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    yield capture
    capture.close()


def test_default_opener_is_captured_by_a_proxy(server: FixtureServer, proxy: FixtureServer) -> None:
    """Negative control: the proxy fixture does capture a request made with the default opener."""
    server.reply("/ok", Reply(body="direct"))
    with contextlib.suppress(MetricsError):
        Requester(direct=False).get(f"{server.url}/ok", {})
    assert proxy.requests, "proxy fixture saw nothing: the control cannot prove the override is direct"


def test_token_is_sent_to_the_repository_api_only_never_to_dependents_or_pypi_stats(harness: Harness) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    seen = {
        "repos": [h for path, h in harness.server.requests if path.startswith("/repos/")],
        "dependents": [h for path, h in harness.server.requests if path.startswith(DEPENDENTS_PATH)],
        "pypistats": [h for path, h in harness.server.requests if path.startswith("/api/packages/")],
    }
    assert all(seen.values()), f"every upstream must be requested, saw {seen}"
    paths = [path for path, _ in harness.server.requests]
    assert f"/api/packages/{PACKAGE}/overall?mirrors=false" in paths
    assert {h.get("authorization") for h in seen["repos"]} == {"Bearer t0ken"}
    assert [h for h in seen["dependents"] + seen["pypistats"] if "authorization" in h] == []


def test_override_requests_ignore_proxy_settings(harness: Harness, proxy: FixtureServer) -> None:
    harness.script_ok()
    assert harness.run(f"--package={PACKAGE}") == 0
    assert proxy.requests == []
    assert [harness.server.count(prefix) for prefix in ("/repos/", DEPENDENTS_PATH, "/api/packages/")] == [1, 1, 1]


def test_override_with_port_out_of_range_rejected() -> None:
    with pytest.raises(MetricsError, match="REPO_STATS_TEST_PYPISTATS_URL is not a valid URL"):
        resolve_endpoints({"REPO_STATS_TEST_PYPISTATS_URL": "http://127.0.0.1:99999"})


@pytest.mark.parametrize(
    ("status", "attempts"), [pytest.param(404, 1, id="not-retried"), pytest.param(503, 2, id="retried-once")]
)
@mock.patch("repo_stats.metrics.sources.time.sleep", autospec=True)
def test_used_by_http_failure_is_reported(
    sleep_mock: mock.Mock, server: FixtureServer, status: int, attempts: int
) -> None:
    server.reply(DEPENDENTS_PATH, Reply(status))
    with pytest.raises(HttpStatusError) as caught:
        fetch_used_by(Requester(direct=True), endpoints(server), REPO)
    assert caught.value.code == status
    assert len(server.requests) == attempts
