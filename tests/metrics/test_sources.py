"""Upstream readers and the request helper: parsing, validation, redirect and proxy safety."""

import contextlib
import json
from collections.abc import Iterator
from datetime import date

import pytest
from conftest import DEPENDENTS_PATH, PACKAGE, REPO, FixtureServer, Harness, Reply, github_payload, pypistats_payload

from repo_stats.metrics.common import MAX_NUMBER, MetricsError
from repo_stats.metrics.sources import (
    MAX_HOPS,
    Endpoints,
    HttpStatusError,
    Requester,
    fetch_daily_downloads,
    fetch_repository,
    parse_used_by,
)
from repo_stats.metrics.sources import resolve_endpoints as _resolve


@pytest.fixture
def other() -> Iterator[FixtureServer]:
    """A second server, standing for a foreign origin."""
    instance = FixtureServer()
    yield instance
    instance.close()


def endpoints(server: FixtureServer) -> Endpoints:
    """Endpoints that all point at one fixture server."""
    return _resolve(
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
        f'<a href="{DEPENDENTS_PATH}?dependent_type=PACKAGE">12 Packages</a>',
        (
            f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">12 Repositories</a>'
            f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">13 Repositories</a>'
        ),
        '<a href="/other/x/network/dependents?dependent_type=REPOSITORY">12 Repositories</a>',
        f'<a href="{DEPENDENTS_PATH}?dependent_type=REPOSITORY">many Repositories</a>',
    ],
)
def test_used_by_strict_single_label(html: str) -> None:
    with pytest.raises(MetricsError):
        parse_used_by(html, DEPENDENTS_PATH)


def test_repository_payload_validation(server: FixtureServer) -> None:
    ep, req = endpoints(server), Requester(direct=True)
    server.reply(f"/repos/{REPO}", github_payload(5))
    info = fetch_repository(req, ep, REPO, None)
    assert (info.id, info.full_name, info.stars) == (4242, REPO, 5)
    for body in (
        {"id": 0, "full_name": REPO, "stargazers_count": 1},
        {"id": 1, "full_name": "bad name", "stargazers_count": 1},
        {"id": 1, "full_name": REPO, "stargazers_count": True},
        {"id": 1, "full_name": REPO, "stargazers_count": -1},
        {"id": 1, "full_name": REPO, "stargazers_count": MAX_NUMBER + 1},
        {"id": 1, "full_name": REPO},
    ):
        server.reply(f"/repos/{REPO}", Reply(body=json.dumps(body)))
        with pytest.raises(MetricsError):
            fetch_repository(req, ep, REPO, None)
    server.reply(f"/repos/{REPO}", Reply(body="[1]"))
    with pytest.raises(MetricsError):
        fetch_repository(req, ep, REPO, None)


def rows(*items: dict, package: str = PACKAGE, kind: str = "overall_downloads") -> Reply:
    """Build a PyPI Stats reply from raw rows."""
    return Reply(body=json.dumps({"package": package, "type": kind, "data": list(items)}))


def row(day: str = "2026-11-01", downloads: object = 1, category: str = "without_mirrors") -> dict:
    """Build one raw row."""
    return {"category": category, "date": day, "downloads": downloads}


@pytest.mark.parametrize(
    "reply",
    [
        rows(row(), row(), package=PACKAGE),
        rows(row(category="with_mirrors")),
        rows(row(downloads=True)),
        rows(row(downloads=-1)),
        rows(row(downloads=MAX_NUMBER + 1)),
        rows(row(day="not-a-date")),
        rows(row(), package="someone-else"),
        rows(row(), kind="recent_downloads"),
        Reply(body=json.dumps({"package": PACKAGE, "type": "overall_downloads", "data": "x"})),
        Reply(404, b"404"),
        Reply(body="404"),
    ],
)
def test_pypistats_invalid_payloads_rejected(server: FixtureServer, reply: Reply) -> None:
    server.reply(f"/api/packages/{PACKAGE}/overall", reply)
    with pytest.raises(MetricsError):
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


def test_response_size_is_bounded(server: FixtureServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("repo_stats.metrics.sources.MAX_RESPONSE_BYTES", 100)
    server.reply("/big", Reply(body=b"x" * 101))
    with pytest.raises(MetricsError, match="exceeds"):
        Requester(direct=True).get(f"{server.url}/big", {})


# ---- redirects -----------------------------------------------------------------------------------------------------


def test_cross_origin_redirect_is_refused_and_token_never_reaches_it(
    server: FixtureServer, other: FixtureServer
) -> None:
    server.reply("/r", Reply(302, b"", {"Location": f"{other.url}/steal"}))
    other.reply("/steal", Reply(body="x"))
    with pytest.raises(MetricsError, match="another origin"):
        Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
    assert other.requests == []


def test_same_port_other_loopback_host_and_other_scheme_are_other_origins(server: FixtureServer) -> None:
    port = server.httpd.server_address[1]
    for location in (f"http://[::1]:{port}/x", f"https://127.0.0.1:{port}/x", f"http://127.0.0.2:{port}/x"):
        server.reply("/r", Reply(302, b"", {"Location": location}))
        server.requests.clear()
        with pytest.raises(MetricsError, match="another origin"):
            Requester(direct=True).get(f"{server.url}/r", {}, token="secret")
        assert [path for path, _ in server.requests] == ["/r"]


def test_same_origin_redirect_is_followed_with_a_fresh_token_per_hop(server: FixtureServer) -> None:
    server.reply("/old", Reply(301, b"", {"Location": "/repositories/1"}))
    server.reply("/repositories/1", Reply(body="done"))
    assert Requester(direct=True).get(f"{server.url}/old", {}, token="secret") == b"done"
    assert [h.get("authorization") for _, h in server.requests] == ["Bearer secret", "Bearer secret"]


def test_redirect_loop_fails_at_hop_limit(server: FixtureServer) -> None:
    server.reply("/loop", Reply(302, b"", {"Location": "/loop"}))
    with pytest.raises(MetricsError, match="too many redirects"):
        Requester(direct=True).get(f"{server.url}/loop", {})
    assert len(server.requests) == MAX_HOPS + 1


def test_error_status_is_reported_with_its_code(server: FixtureServer) -> None:
    server.reply("/e", Reply(429, b"slow down"))
    with pytest.raises(HttpStatusError) as caught:
        Requester(direct=True).get(f"{server.url}/e", {})
    assert caught.value.code == 429


def test_rename_lookup_redirect_to_other_origin_fails_the_run(harness: Harness, other: FixtureServer) -> None:
    harness.script_ok()
    harness.server.reply("/repos/acme/old", Reply(301, b"", {"Location": f"{other.url}/repos/x"}))
    from test_state import V1_WEEKS, adopt, v1_svg

    assert adopt(harness, v1_svg("acme/old", PACKAGE, V1_WEEKS)) == 1
    assert other.requests == []


def test_initial_repository_request_redirect_to_other_origin_fails_the_run(
    harness: Harness, other: FixtureServer
) -> None:
    harness.server.reply(f"/repos/{REPO}", Reply(301, b"", {"Location": f"{other.url}/repos/x"}))
    assert harness.run() == 1
    assert other.requests == []


# ---- proxy ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def proxy(server: FixtureServer, monkeypatch: pytest.MonkeyPatch) -> FixtureServer:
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


def test_override_requests_ignore_proxy_settings(harness: Harness, proxy: FixtureServer) -> None:
    harness.script_ok()
    assert harness.run() == 0
    assert proxy.requests == []
    assert harness.server.requests
