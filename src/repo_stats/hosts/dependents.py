"""Reader of the GitHub dependents pages, the only place that lists who depends on a project (there is no API)."""

import logging
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import count
from urllib.parse import parse_qs, urljoin, urlsplit

from tqdm import tqdm

from repo_stats.metrics.common import MetricsError, check_repository
from repo_stats.metrics.sources import HttpStatusError, Requester

GITHUB_WEB = "https://github.com"
#: Waits in seconds before a failed page is requested again; GitHub answers fast paging with HTTP 429
RETRY_WAITS = (10, 30, 60, 120, 240)
#: Reason of an incomplete list after Ctrl+C
STOPPED_BY_USER = "stopped by the user"
#: Pause in seconds between two pages
PAGE_PAUSE = 2
#: Icons that mark the two numbers of a row; the CSS classes for the layout change too often to rely on
_NUMBER_ICONS = {"octicon-star": "stars", "octicon-repo-forked": "forks"}
_NUMBER = re.compile(r"[0-9]{1,3}(,[0-9]{3})*|[0-9]+")
#: label of the two tabs above the list, with GitHub's own totals
_TOTAL = re.compile(r"(?P<count>[0-9][0-9,]*)\s+(?P<type>Repository|Repositories|Packages?)")


@dataclass(frozen=True)
class Dependent:
    """One repository that depends on the project."""

    repository: str
    stars: int
    forks: int
    #: who lists it
    source: str = "GitHub"


@dataclass(frozen=True)
class DependentsPage:
    """What one page holds."""

    dependents: list[Dependent]
    #: link to the next page, None on the last one
    next_url: str | None
    #: all entries of the page, also those without a repository
    entry_count: int
    #: GitHub's own totals by type, empty when the page does not show them
    totals: dict[str, int]


@dataclass(frozen=True)
class DependentsList:
    """The repositories that depend on a project, without repetition, and how far the reading got."""

    dependents: list[Dependent]
    #: whether the list was read to its end
    is_complete: bool
    #: all entries that the pages list, also repeated ones and those without a repository
    entry_count: int = 0
    #: number of dependents that GitHub states, None when unknown
    total: int | None = None


class IncompleteDependentsError(MetricsError):
    """The reading stopped after some pages; `found` holds the dependents from them."""

    def __init__(self, reason: str, found: list[Dependent]) -> None:
        """Keep what was read next to the reason."""
        super().__init__(reason)
        self.found = found


class _PageParser(HTMLParser):
    """Collect the rows of one dependents page and the link to the next page."""

    def __init__(self) -> None:
        """Start outside any row."""
        super().__init__()
        self.rows: list[dict[str, str]] = []
        self.next_url: str | None = None
        self.totals: dict[str, int] = {}
        #: all rows of the list, to notice one that was not understood
        self.row_count = 0
        #: packages without a repository, shown for the user `ghost`; their rows have no link and no numbers
        self.ghost_count = 0
        #: whether `Next` was seen, which the last page shows too, without a link
        self.has_next_button = False
        self.is_empty_list = False
        self._in_pagination = False
        self._in_empty_heading = False
        self._number: str | None = None
        self._link: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a row, or note what the next text belongs to."""
        values = {name: value or "" for name, value in attrs}
        classes = values.get("class", "").split()
        if "Box-row" in classes:
            self.row_count += 1
        if values.get("data-test-id") == "dg-repo-pkg-dependent":
            self.rows.append({})
        elif values.get("data-test-selector") == "pagination":
            self._in_pagination = True
        elif "blankslate-heading" in classes:
            self._in_empty_heading = True
        elif tag == "img" and values.get("alt") == "@ghost":
            self.ghost_count += 1
        elif tag == "a":
            self._link = values.get("href")
            if self.rows and values.get("data-hovercard-type") == "repository":
                self.rows[-1].setdefault("repository", (self._link or "").strip("/"))
        elif tag == "svg" and self.rows:
            self._number = next((_NUMBER_ICONS[name] for name in classes if name in _NUMBER_ICONS), None)

    def handle_data(self, data: str) -> None:
        """Take the number after an icon, the target of the `Next` link, or the note about an empty list."""
        text = data.strip()
        if not text:
            return
        if self._number:
            self.rows[-1].setdefault(self._number, text)
            self._number = None
        elif self._in_pagination and text == "Next":
            self.has_next_button = True
            self.next_url = self._link
        elif self._link and "/network/dependents?" in self._link and (label := _TOTAL.fullmatch(text)):
            name = "package" if label["type"].startswith("Package") else "repository"
            self.totals[name] = int(label["count"].replace(",", ""))
        elif self._in_empty_heading and "found any dependents" in text:
            self.is_empty_list = True

    def handle_endtag(self, tag: str) -> None:
        """Close a link, the text next to an icon, or the heading of an empty list."""
        if tag == "a":
            self._link = None
        elif tag == "span":
            self._number = None
        elif tag == "h2":
            self._in_empty_heading = False


def parse_dependents(page: str) -> DependentsPage:
    """Read one dependents page.

    Args:
        page: HTML of the page

    Returns:
        the listed repositories, the link to the next page, and the counts

    Raises:
        MetricsError: If the page does not look like a list of dependents, so that a change of the page by GitHub is
            not taken for a project without dependents.
    """
    parser = _PageParser()
    parser.feed(page)
    parser.close()
    is_understood = parser.row_count == len(parser.rows) + parser.ghost_count
    is_list = parser.row_count > 0 and parser.has_next_button
    if not is_understood or is_list == parser.is_empty_list:
        raise MetricsError("the GitHub dependents page has an unknown layout")
    try:
        dependents = [
            Dependent(
                repository=check_repository(row["repository"]),
                stars=_parse_number(row["stars"]),
                forks=_parse_number(row["forks"]),
            )
            for row in parser.rows
        ]
    except (KeyError, ValueError) as error:
        raise MetricsError("the GitHub dependents page has a row that cannot be read") from error
    return DependentsPage(dependents, parser.next_url, parser.row_count, parser.totals)


def _parse_number(text: str) -> int:
    """Read an exact count, and refuse a rounded one.

    >>> _parse_number("1,234")
    1234
    >>> _parse_number("1.2k")
    Traceback (most recent call last):
    ...
    ValueError: not a count: 1.2k
    """
    if not _NUMBER.fullmatch(text):
        raise ValueError(f"not a count: {text}")
    return int(text.replace(",", ""))


def _check_next_url(url: str, dependent_type: str) -> str:
    """Refuse a link that leaves the list; the owner and name may differ, because GitHub redirects a renamed one."""
    parts = urlsplit(url)
    is_same_list = parts.path.endswith("/network/dependents") and parse_qs(parts.query).get("dependent_type") == [
        dependent_type.upper()
    ]
    if not (url.startswith(f"{GITHUB_WEB}/") and is_same_list):
        raise MetricsError("the GitHub dependents page links to another list")
    return url


def request_page(
    requester: Requester, url: str, accept: str = "text/html", waits: tuple[int, ...] = RETRY_WAITS
) -> str:
    """Request one page, and again after a wait when the failure may be temporary."""
    for wait in (*waits, None):
        try:
            return requester.get(url, {"Accept": accept}).decode("utf-8", errors="replace")
        except MetricsError as error:
            is_final = isinstance(error, HttpStatusError) and error.code != 429 and error.code < 500
            if is_final or wait is None:
                raise
            logging.warning("%s; next attempt in %s seconds", error, wait)
            time.sleep(wait)
    raise AssertionError  # pragma: no cover


def fetch_dependents(repo_name: str, dependent_type: str, max_pages: int | None) -> DependentsList:
    """Read the dependents of a repository page by page, in the order GitHub lists them.

    Args:
        repo_name: repository as `owner/name`
        dependent_type: `repository` or `package`
        max_pages: number of pages to read at most, all when None; GitHub shows 30 entries on each

    Returns:
        the listed repositories, whether the list was read to its end, and the counts

    Raises:
        MetricsError: If the first page cannot be read.
        IncompleteDependentsError: If a later page cannot be read, or the user stops the run.
    """
    first_url = f"{GITHUB_WEB}/{check_repository(repo_name)}/network/dependents?dependent_type={dependent_type.upper()}"
    requester = Requester()
    found: dict[str, Dependent] = {}
    url: str | None = first_url
    visited = set()
    entry_count, total = 0, None
    pages = count() if max_pages is None else range(max_pages)
    try:
        for number in tqdm(pages, desc=f"Fetching {dependent_type} dependents", unit="page"):
            if number:
                time.sleep(PAGE_PAUSE)
            visited.add(url)
            page = parse_dependents(request_page(requester, url))
            found.update((dependent.repository, dependent) for dependent in page.dependents)
            entry_count += page.entry_count
            total = page.totals.get(dependent_type, total)
            url = _check_next_url(urljoin(first_url, page.next_url), dependent_type) if page.next_url else None
            if not url:
                break
            if url in visited:
                raise MetricsError("the GitHub dependents pages link in a circle")
    except (MetricsError, KeyboardInterrupt) as error:
        if not found and isinstance(error, MetricsError):
            raise
        raise IncompleteDependentsError(str(error) or STOPPED_BY_USER, list(found.values())) from error
    return DependentsList(list(found.values()), url is None, entry_count, total)
