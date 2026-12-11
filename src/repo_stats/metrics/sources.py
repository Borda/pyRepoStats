"""Upstream readers: GitHub REST, the GitHub dependents page, PyPI Stats, and the one request helper."""

import contextlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from repo_stats.metrics.common import MetricsError, check_number, check_repository, normalize_package
from repo_stats.metrics.periods import DailyDownloads

MAX_RESPONSE_BYTES = 5_000_000
MAX_HOPS = 5
USER_AGENT = "repo-stats-metrics"
#: The one GitHub API base: the request default and the reference of the run's token-safety check.
GITHUB_API = "https://api.github.com"
ENV_TEST_GITHUB_API = "REPO_STATS_TEST_GITHUB_API_URL"
ENV_TEST_PYPISTATS = "REPO_STATS_TEST_PYPISTATS_URL"
ENV_TEST_DEPENDENTS = "REPO_STATS_TEST_DEPENDENTS_URL"
_LOOPBACK = {"127.0.0.1", "::1"}
_DEPENDENTS_LABEL = re.compile(r"(?P<count>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\s+(?:Repository|Repositories)")
_RETRY_DELAY_SECONDS = 1.0


class HttpStatusError(MetricsError):
    """A request ended with an HTTP error status."""

    def __init__(self, code: int, url: str) -> None:
        """Remember the status code."""
        super().__init__(f"request failed with HTTP {code}: {url}")
        self.code = code


@dataclass(frozen=True)
class Endpoints:
    """Base URLs of the three upstream services."""

    github_api: str = GITHUB_API
    pypistats: str = "https://pypistats.org"
    github_web: str = "https://github.com"
    #: Whether any base URL is a test override (such a run uses a direct connection, no proxy).
    overridden: bool = False
    #: Whether the GitHub API base is a validated loopback override.
    api_overridden: bool = False


def _loopback_base(value: str, variable: str) -> str:
    """Validate a test override and return it as ``scheme://host:port``.

    Only the numeric loopback addresses ``127.0.0.1`` and ``::1`` are accepted, never a name such as
    ``localhost``, so a token can never be sent to another host through an override.

    Examples:
        >>> _loopback_base("http://127.0.0.1:8080", "V")
        'http://127.0.0.1:8080'
        >>> _loopback_base("http://[::1]:9", "V")
        'http://[::1]:9'
    """
    try:
        parts = urlsplit(value)
        port = parts.port
        host = parts.hostname
    except ValueError as error:
        msg = f"{variable} is not a valid URL"
        raise MetricsError(msg) from error
    if (
        parts.scheme not in {"http", "https"}
        or host not in _LOOPBACK
        or port is None
        or parts.username is not None
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        msg = f"{variable} must be http(s)://127.0.0.1:PORT or http(s)://[::1]:PORT"
        raise MetricsError(msg)
    return f"{parts.scheme}://{'[::1]' if host == '::1' else host}:{port}"


def resolve_endpoints(env: Mapping[str, str]) -> Endpoints:
    """Build the endpoints from the environment, validating every test override.

    Raises:
        MetricsError: If an override is set and is not a numeric loopback address.
    """
    api = env.get(ENV_TEST_GITHUB_API, "")
    stats = env.get(ENV_TEST_PYPISTATS, "")
    web = env.get(ENV_TEST_DEPENDENTS, "")
    defaults = Endpoints()
    return Endpoints(
        github_api=_loopback_base(api, ENV_TEST_GITHUB_API) if api else defaults.github_api,
        pypistats=_loopback_base(stats, ENV_TEST_PYPISTATS) if stats else defaults.pypistats,
        github_web=_loopback_base(web, ENV_TEST_DEPENDENTS) if web else defaults.github_web,
        overridden=bool(api or stats or web),
        api_overridden=bool(api),
    )


def _origin(url: str) -> tuple[str, str, int]:
    """Return scheme, host and port of an absolute URL."""
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme, 0)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or default


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand redirects to the caller: urllib's own handler would copy every header, ``Authorization`` included."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Refuse to follow, so the caller sees the redirect as an ``HTTPError``."""
        return


class Requester:
    """The one request helper: bounded bodies, a per-hop token, same-origin redirects only.

    Args:
        direct: Use a direct connection and ignore ``HTTP_PROXY`` (set for test overrides).
    """

    def __init__(self, *, direct: bool = False) -> None:
        """Build the opener."""
        handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
        if direct:
            handlers.insert(0, urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def get(self, url: str, headers: Mapping[str, str], *, token: str | None = None) -> bytes:
        """Fetch one bounded response body.

        The token is attached to each hop itself and never copied to a redirected request. A redirect is followed
        only to the same origin (scheme, host and port) as ``url`` and for at most ``MAX_HOPS`` redirects.

        Raises:
            HttpStatusError: On an HTTP error status.
            MetricsError: On a transport failure, a foreign-origin redirect, a longer chain or a too large body.
        """
        origin = _origin(url)
        current = url
        for _ in range(MAX_HOPS + 1):
            hop_headers = {"User-Agent": USER_AGENT, **headers}
            if token:
                hop_headers["Authorization"] = f"Bearer {token}"
            location = self._one_hop(current, hop_headers)
            if isinstance(location, bytes):
                return location
            try:
                current = urljoin(current, location)
                same_origin = _origin(current) == origin
            except ValueError as error:
                msg = f"redirect to an invalid URL: {url}"
                raise MetricsError(msg) from error
            if not same_origin:
                msg = f"redirect to another origin refused: {url}"
                raise MetricsError(msg)
        msg = f"too many redirects: {url}"
        raise MetricsError(msg)

    def _one_hop(self, url: str, headers: Mapping[str, str]) -> bytes | str:
        """Issue one request; return the body, or the ``Location`` of a redirect."""
        try:
            with self._opener.open(urllib.request.Request(url, headers=dict(headers)), timeout=30) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            location = error.headers.get("Location") if error.code in {301, 302, 303, 307, 308} else None
            if location:
                return location
            raise HttpStatusError(error.code, url) from error
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as error:
            msg = f"request failed ({type(error).__name__}): {url}"
            raise MetricsError(msg) from error
        if len(body) > MAX_RESPONSE_BYTES:
            msg = f"response exceeds {MAX_RESPONSE_BYTES:,} bytes: {url}"
            raise MetricsError(msg)
        return body


def _json_object(body: bytes, url: str) -> dict[str, object]:
    """Decode a JSON object response."""
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError) as error:  # bad encoding or syntax, an over-long integer, deep nesting
        msg = f"invalid JSON from {url}"
        raise MetricsError(msg) from error
    if not isinstance(payload, dict):
        msg = f"JSON from {url} is not an object"
        raise MetricsError(msg)
    return payload


@contextlib.contextmanager
def _reading(source: str) -> Iterator[None]:
    """Turn any error met while reading ``source`` into a ``MetricsError``.

    Content from outside can break a parser in ways no list of exception types foresees, and an unreadable optional
    metric must then become a warning, not end the run.
    """
    try:
        yield
    except MetricsError:
        raise
    except Exception as error:
        msg = f"{source} could not be read ({type(error).__name__})"
        raise MetricsError(msg) from error


@dataclass(frozen=True)
class RepositoryInfo:
    """What the GitHub REST response says about a repository."""

    id: int
    full_name: str
    stars: int
    #: UTC date the repository was created on; ``None`` when the response carries none.
    created_at: date | None = None


def _created_date(value: object) -> date | None:
    """Read the ``created_at`` timestamp of a repository response as a UTC date (``None`` when absent).

    Examples:
        >>> _created_date("2026-10-26T23:30:00-02:00")
        datetime.date(2026, 10, 27)
        >>> _created_date(None) is None
        True

    Raises:
        MetricsError: If the value is present but not an ISO 8601 timestamp with a UTC date in the calendar range.
    """
    if value is None:
        return None
    try:
        stamp = datetime.fromisoformat(value)  # type: ignore[arg-type]  # a non-string raises TypeError
        return (stamp.astimezone(UTC) if stamp.tzinfo else stamp).date()
    except (TypeError, ValueError, OverflowError) as error:  # the shift to UTC can leave years 1 to 9999
        msg = "GitHub repository created_at is not a timestamp"
        raise MetricsError(msg) from error


@_reading("the GitHub repository")
def fetch_repository(requester: Requester, endpoints: Endpoints, repository: str, token: str | None) -> RepositoryInfo:
    """Read the ID, canonical name, star count and creation date of a repository (rename redirects are followed).

    Raises:
        MetricsError: On a request failure or an invalid payload.
    """
    owner, name = (quote(part, safe="") for part in check_repository(repository).split("/"))
    url = f"{endpoints.github_api}/repos/{owner}/{name}"
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    payload = _json_object(requester.get(url, headers, token=token), url)
    full_name = payload.get("full_name")
    repo_id = check_number(payload.get("id"), "GitHub repository id")
    if not repo_id or not isinstance(full_name, str):
        msg = "GitHub response has no repository id or full_name"
        raise MetricsError(msg)
    stars = check_number(payload.get("stargazers_count"), "stars")
    return RepositoryInfo(repo_id, check_repository(full_name), stars, _created_date(payload.get("created_at")))


class _DependentsParser(HTMLParser):
    """Collect the ``N Repositories`` label of links to the repository dependents view."""

    def __init__(self, dependents_path: str) -> None:
        """Start outside any link."""
        super().__init__()
        self._path = dependents_path
        self.counts: set[str] = set()
        self._label: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a label only inside a link to this repository's dependents view."""
        if tag != "a":
            return
        self._label = None
        try:
            link = urlsplit(dict(attrs).get("href") or "")
        except ValueError:
            return
        if (
            (link.scheme, link.netloc) in {("", ""), ("https", "github.com")}
            and link.path == self._path
            and parse_qs(link.query).get("dependent_type") == ["REPOSITORY"]
        ):
            self._label = []

    def handle_data(self, data: str) -> None:
        """Collect text inside an open label."""
        if self._label is not None:
            self._label.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Accept a complete label."""
        if tag != "a" or self._label is None:
            return
        match = _DEPENDENTS_LABEL.fullmatch(" ".join(self._label).strip())
        if match is not None:
            self.counts.add(match.group("count").replace(",", ""))
        self._label = None


def parse_used_by(page: str, dependents_path: str) -> int:
    """Extract the dependent-repository count from the GitHub dependents page (no API exists for it).

    Examples:
        >>> parse_used_by(
        ...     '<a href="/o/p/network/dependents?dependent_type=REPOSITORY"><svg></svg> 1,209 Repositories</a>',
        ...     "/o/p/network/dependents",
        ... )
        1209
    """
    parser = _DependentsParser(dependents_path)
    parser.feed(page)
    parser.close()
    if len(parser.counts) != 1:
        msg = "GitHub dependents page has no repository count or conflicting counts"
        raise MetricsError(msg)
    try:
        count = int(parser.counts.pop())
    except ValueError as error:  # more digits than Python converts
        msg = "GitHub dependents page count is not a usable number"
        raise MetricsError(msg) from error
    return check_number(count, "used_by")


@_reading("the GitHub dependents page")
def fetch_used_by(requester: Requester, endpoints: Endpoints, repository: str) -> int:
    """Read the Used by count; HTTP 429 or 5xx is retried once after a fixed delay (two requests at most).

    Raises:
        MetricsError: If the page cannot be read or has no single count.
    """
    owner, name = (quote(part, safe="") for part in check_repository(repository).split("/"))
    path = f"/{owner}/{name}/network/dependents"
    for attempt in range(2):
        try:
            body = requester.get(f"{endpoints.github_web}{path}", {"Accept": "text/html"})
        except HttpStatusError as error:
            if attempt or not (error.code == 429 or error.code >= 500):
                raise
            time.sleep(_RETRY_DELAY_SECONDS)
        else:
            return parse_used_by(body.decode("utf-8", errors="replace"), path)
    raise AssertionError  # pragma: no cover


@_reading("the PyPI Stats report")
def fetch_daily_downloads(requester: Requester, endpoints: Endpoints, package: str) -> DailyDownloads:
    """Read PyPI Stats daily downloads without mirrors.

    Args:
        requester: Request helper.
        endpoints: Base URLs.
        package: Normalized PyPI package name.

    Raises:
        MetricsError: On a request failure or an invalid payload (a 404 included).
    """
    url = f"{endpoints.pypistats}/api/packages/{quote(package, safe='')}/overall?mirrors=false"
    payload = _json_object(requester.get(url, {"Accept": "application/json"}), url)
    returned = payload.get("package")
    same = isinstance(returned, str) and normalize_package(returned) == package
    if not same:
        msg = "PyPI Stats response does not match the requested package"
        raise MetricsError(msg)
    if payload.get("type") != "overall_downloads":
        msg = "PyPI Stats response is not an overall downloads report"
        raise MetricsError(msg)
    rows = payload.get("data")
    if not isinstance(rows, list):
        msg = "PyPI Stats response has no daily data"
        raise MetricsError(msg)
    counts: dict[date, int] = {}
    for row in rows:
        try:
            if row["category"] != "without_mirrors":
                raise ValueError("category")
            day = date.fromisoformat(row["date"])
            count = check_number(row["downloads"], "downloads")
        except (KeyError, TypeError, ValueError, MetricsError) as error:
            msg = "PyPI Stats response has an invalid download row"
            raise MetricsError(msg) from error
        if day in counts:
            msg = f"PyPI Stats response has duplicate data for {day.isoformat()}"
            raise MetricsError(msg)
        counts[day] = count
    return DailyDownloads(counts)
