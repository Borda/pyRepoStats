"""Reader of the GitHub dependents pages, the only place that lists who depends on a project (there is no API)."""

import logging
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

from tqdm import tqdm

from repo_stats.metrics.common import MetricsError, check_repository
from repo_stats.metrics.sources import HttpStatusError, Requester

GITHUB_WEB = "https://github.com"
#: Waits in seconds before a failed page is requested again; GitHub answers fast paging with HTTP 429
RETRY_WAITS = (10, 30, 60)
#: Pause in seconds between two pages
PAGE_PAUSE = 1
#: Icons that mark the two numbers of a row; the CSS classes for the layout change too often to rely on
_NUMBER_ICONS = {"octicon-star": "stars", "octicon-repo-forked": "forks"}


@dataclass(frozen=True)
class Dependent:
    """One repository that depends on the project."""

    repository: str
    stars: int
    forks: int


class _PageParser(HTMLParser):
    """Collect the rows of one dependents page and the link to the next page."""

    def __init__(self) -> None:
        """Start outside any row."""
        super().__init__()
        self.rows: list[dict[str, str]] = []
        self.next_url: str | None = None
        #: a package without a repository, shown for the user `ghost`; its row has no link and no numbers
        self.has_ghost = False
        self.has_pagination = False
        self.is_empty_list = False
        self._number: str | None = None
        self._link: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a row, or note what the next text belongs to."""
        values = {name: value or "" for name, value in attrs}
        classes = values.get("class", "").split()
        if values.get("data-test-id") == "dg-repo-pkg-dependent":
            self.rows.append({})
        elif values.get("data-test-selector") == "pagination":
            self.has_pagination = True
        elif "blankslate-heading" in classes:
            self.is_empty_list = True
        elif tag == "img" and values.get("alt") == "@ghost":
            self.has_ghost = True
        elif tag == "a":
            self._link = values.get("href")
            if self.rows and values.get("data-hovercard-type") == "repository":
                self.rows[-1].setdefault("repository", (self._link or "").strip("/"))
        elif tag == "svg" and self.rows:
            self._number = next((_NUMBER_ICONS[name] for name in classes if name in _NUMBER_ICONS), None)

    def handle_data(self, data: str) -> None:
        """Take the number after an icon, or the target of the `Next` link."""
        text = data.strip()
        if not text:
            return
        if self._number:
            self.rows[-1].setdefault(self._number, text)
            self._number = None
        elif self.has_pagination and self._link and text == "Next":
            self.next_url = self._link

    def handle_endtag(self, tag: str) -> None:
        """Close a link."""
        if tag == "a":
            self._link = None


def parse_dependents(page: str) -> tuple[list[Dependent], str | None]:
    """Read one dependents page.

    Args:
        page: HTML of the page

    Returns:
        the listed repositories, and the link to the next page or None on the last one

    Raises:
        MetricsError: If the page does not look like a list of dependents, so that a change of the page by GitHub is
            not taken for a project without dependents.
    """
    parser = _PageParser()
    parser.feed(page)
    parser.close()
    is_list = parser.has_pagination and (parser.rows or parser.has_ghost)
    if not (is_list or parser.is_empty_list):
        raise MetricsError("the GitHub dependents page has an unknown layout")
    try:
        dependents = [
            Dependent(
                repository=check_repository(row["repository"]),
                stars=int(row["stars"].replace(",", "")),
                forks=int(row["forks"].replace(",", "")),
            )
            for row in parser.rows
        ]
    except (KeyError, ValueError) as error:
        raise MetricsError("the GitHub dependents page has a row that cannot be read") from error
    return dependents, parser.next_url


def _request_page(requester: Requester, url: str) -> str:
    """Request one page, and again after a wait when the failure may be temporary."""
    for wait in (*RETRY_WAITS, None):
        try:
            return requester.get(url, {"Accept": "text/html"}).decode("utf-8", errors="replace")
        except MetricsError as error:
            is_final = isinstance(error, HttpStatusError) and error.code != 429 and error.code < 500
            if is_final or wait is None:
                raise
            logging.warning("%s; next attempt in %s seconds", error, wait)
            time.sleep(wait)
    raise AssertionError  # pragma: no cover


def fetch_dependents(repo_name: str, dependent_type: str, max_pages: int) -> tuple[list[Dependent], bool]:
    """Read the dependents of a repository page by page, in the order GitHub lists them.

    Args:
        repo_name: repository as `owner/name`
        dependent_type: `repository` or `package`
        max_pages: number of pages to read at most, GitHub shows 30 entries on each

    Returns:
        the listed repositories without repetition, and whether the list was read to its end

    Raises:
        MetricsError: If a page cannot be read.
    """
    first_url = f"{GITHUB_WEB}/{check_repository(repo_name)}/network/dependents?dependent_type={dependent_type.upper()}"
    requester = Requester()
    found: dict[str, Dependent] = {}
    url: str | None = first_url
    for number in tqdm(range(max_pages), desc=f"Fetching {dependent_type} dependents", unit="page"):
        if number:
            time.sleep(PAGE_PAUSE)
        dependents, link = parse_dependents(_request_page(requester, url))
        found.update((dependent.repository, dependent) for dependent in dependents)
        url = urljoin(first_url, link) if link else None
        if not url:
            break
        if not url.startswith(f"{GITHUB_WEB}/"):
            raise MetricsError("the GitHub dependents page links to another site")
    return list(found.values()), url is None
