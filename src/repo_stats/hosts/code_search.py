"""Search of public code on GitHub for files that require a Python package, for dependents that no index lists."""

import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from json import JSONDecodeError

from github import GithubException, RateLimitExceededException
from github.Requester import Requester
from requests.exceptions import RequestException
from tqdm import tqdm

from repo_stats.hosts.dependents import STOPPED_BY_USER, Dependent, IncompleteDependentsError
from repo_stats.metrics.common import MetricsError, check_number, check_repository

SEARCH_NAME = "code search"
#: Where Python projects state their requirements; lock files are left out, they also hold indirect ones
_FILE_FILTERS = (
    "filename:requirements extension:txt",
    "path:requirements extension:txt",
    "filename:pyproject.toml",
    "filename:setup.py",
    "filename:setup.cfg",
    "filename:environment extension:yml extension:yaml",
    "filename:Pipfile -extension:lock",
)
#: Pause in seconds before each search; GitHub allows ten in a minute
SEARCH_PAUSE = 6.5
#: Waits in seconds before a request is repeated: PyGithub repeats a lost connection without any pause, so a short gap
#: in the network would end a long search; and the limit, shared with other programs, resets after a minute
_RETRY_WAITS = (10, 61, 120)
_PAGE_SIZE = 100
#: GitHub shows only this many results of one search, so a larger one is split by the size of the files
_MAX_RESULTS = 1000
#: GitHub searches only files below 384 KB
_MAX_FILE_SIZE = 384 * 1024
_REPOSITORIES_QUERY = (
    "query($ids: [ID!]!) {nodes(ids: $ids) {... on Repository {nameWithOwner isPrivate stargazerCount forkCount}}}"
)
_COMMENT = re.compile(r"(^|[\s\[(,])#.*")
#: settings of a project file that name packages without requiring them
_OTHER_SETTING = re.compile(r"\s*(module|keywords|known[-_][\w-]+)\s*=")


@dataclass(frozen=True)
class _Search:
    """One search, limited to files of some size."""

    text: str
    min_size: int = 0
    max_size: int = _MAX_FILE_SIZE

    @property
    def query(self) -> str:
        """The search as GitHub reads it."""
        return f"{self.text} size:{self.min_size}..{self.max_size}"

    def split(self) -> list["_Search"]:
        """Halve the range of sizes on a logarithmic scale, because most files are small.

        >>> [part.query for part in _Search("x", 0, 99).split()]
        ['x size:0..9', 'x size:10..99']
        >>> _Search("x", 5, 5).split()
        []
        """
        if self.min_size == self.max_size:
            return []
        middle = max(self.min_size, int(((self.min_size + 1) * (self.max_size + 1)) ** 0.5) - 1)
        return [_Search(self.text, self.min_size, middle), _Search(self.text, middle + 1, self.max_size)]


def _spellings(package: str) -> list[str]:
    """List how a requirement may write the name; the search tells `-` from `_`, but pip does not.

    >>> _spellings("My.pkg_name"), _spellings("tool")
    (['my-pkg-name', 'my.pkg_name', 'my_pkg_name'], ['tool'])
    """
    name = package.lower()
    return sorted({name, *(re.sub(r"[-_.]+", separator, name) for separator in "-_")})


def is_required(package: str, path: str, fragment: str) -> bool:
    """Tell a requirement from another mention of the package, such as a comment or a longer name.

    Args:
        package: name of the package
        path: path of the file
        fragment: lines of the file around the match

    Examples:
        >>> is_required("my-tool", "requirements.txt", "numpy\\nMy_Tool[all]>=1.2  # comment")
        True
        >>> is_required("my-tool", "requirements.txt", "# my-tool\\nmy-tool-extra==1\\ntypes-my-tool")
        False
        >>> is_required("my-tool", "pyproject.toml", 'cli = ["my-tool>=1"]')
        True
        >>> is_required("my-tool", "pyproject.toml", 'name = "my-tool"')
        False
    """
    name = r"[-_.]+".join(re.escape(part) for part in re.split(r"[-_.]+", package))
    named = rf"{name}\s*(\[[^\]]*\]\s*)?"
    lines = [_COMMENT.sub("", line) for line in fragment.splitlines() if not _OTHER_SETTING.match(line)]
    # an item of a list; a key, or a plain value such as the name of the project, is no requirement
    item = rf"""(^|[^\s=:])\s*(["']){named}"""
    patterns = [rf"{item}[(=<>!~;@]"]
    if not any(re.search(rf"""["']{name}\.\*""", line, re.IGNORECASE) for line in lines):  # modules of a type checker
        patterns.append(rf"{item}\2(?!\s*[=:])")
    if path.endswith((".toml", "Pipfile")):
        patterns.append(rf"""^\s*["']?{name}["']?\s*=\s*(["'][\^~=<>!*\d]|\[?\s*\{{)""")
    elif not path.endswith(".py"):
        version = r"[(=<>!~;@\d]" if path.endswith((".yml", ".yaml")) else r"[(=<>!~;@]"  # conda allows `name 1.2`
        patterns.append(rf"^\s*(-\s+|install_requires\s*=\s*)?([\w.-]+::)?{named}({version}|$)")
    return any(re.search(pattern, line, re.IGNORECASE) for pattern in patterns for line in lines)


def _request(requester: Requester, verb: str, url: str, **content: dict) -> dict:
    """Send one request, and again after a wait when the failure may be temporary."""
    for wait in (*_RETRY_WAITS, None):
        try:
            return requester.requestJsonAndCheck(verb, url, **content)[1]
        except (GithubException, RequestException, JSONDecodeError) as error:
            is_final = isinstance(error, GithubException) and not (
                isinstance(error, RateLimitExceededException) or error.status == 429
            )
            if is_final or wait is None:
                raise
            logging.warning("The %s was interrupted: %s; next attempt in %s seconds", SEARCH_NAME, _name(error), wait)
            time.sleep(wait)
    raise AssertionError  # pragma: no cover


def _name(error: Exception) -> str:
    """Describe a failure without its text, which may hold the whole answer."""
    return f"HTTP {error.status}" if isinstance(error, GithubException) else type(error).__name__


def _request_search(requester: Requester, query: str, page: int) -> dict:
    """Request one page of results."""
    time.sleep(SEARCH_PAUSE)
    parameters = {"q": query, "per_page": _PAGE_SIZE, "page": page}
    headers = {"Accept": "application/vnd.github.text-match+json"}  # adds the lines around each match
    return _request(requester, "GET", "/search/code", parameters=parameters, headers=headers)


def _search_files(requester: Requester, package: str, max_pages: int | None) -> Iterator[list[dict]]:
    """Read the results page by page, and split each search that has more than GitHub shows."""
    searches = [_Search(f'"{name}" {files}') for files in _FILE_FILTERS for name in _spellings(package)]
    searches.reverse()  # taken from the end
    page_count = 0
    with tqdm(desc=f"Searching code for {package}", unit="page") as progress:
        while searches:
            search = searches.pop()
            page, last_page = 1, 1
            while page <= last_page:
                if page_count == max_pages:
                    logging.warning("Reached --max_pages, the %s may find more uses of %s", SEARCH_NAME, package)
                    return
                answer = _request_search(requester, search.query, page)
                page_count += 1
                progress.update()
                if answer["incomplete_results"]:
                    logging.warning("GitHub ran out of time, some files may be missing: %s", search.query)
                yield answer["items"]
                total = check_number(answer["total_count"], "total_count")
                parts = search.split() if total > _MAX_RESULTS else []
                if parts:
                    searches += reversed(parts)
                    break
                # the count may change from page to page, so a lower one does not end the reading
                last_page = max(last_page, -(-min(total, _MAX_RESULTS) // _PAGE_SIZE))
                if page == last_page and total > _MAX_RESULTS:  # the files have the same size
                    logging.warning("GitHub shows only %s of %s files: %s", _MAX_RESULTS, total, search.query)
                page += 1


def _fetch_repositories(requester: Requester, node_ids: list[str]) -> list[Dependent]:
    """Look up the current name, stars and forks, which the search does not give."""
    # not `graphql_query`, which fails for all when one repository was deleted since the search saw it
    body = {"query": _REPOSITORIES_QUERY, "variables": {"ids": node_ids}}
    answer = _request(requester, "POST", requester.graphql_url, input=body)
    if problems := {error.get("type") for error in answer.get("errors", [])} - {"NOT_FOUND"}:
        logging.warning("GitHub did not give all repositories that the %s found: %s", SEARCH_NAME, problems)
    return [
        Dependent(
            repository=check_repository(node["nameWithOwner"]),
            stars=check_number(node["stargazerCount"], "stars"),
            forks=check_number(node["forkCount"], "forks"),
            source=SEARCH_NAME,
        )
        for node in answer["data"]["nodes"]
        if node and node["isPrivate"] is False  # it may have changed since the search saw it
    ]


def _find_users(items: list[dict], package: str) -> set[str]:
    """Take the node IDs of the public repositories whose files require the package."""
    return {
        item["repository"]["node_id"]
        for item in items
        # the token of the user also finds their private repositories, which must not end up in a shared table
        if item["repository"]["private"] is False
        and any(is_required(package, item["path"], match["fragment"]) for match in item["text_matches"])
    }


def search_dependents(
    requester: Requester, repo_name: str, packages: list[str], max_pages: int | None
) -> list[Dependent]:
    """Find the public repositories with a file that requires one of the packages.

    Args:
        requester: connection to the GitHub API, with a token
        repo_name: repository of the packages as `owner/name`, left out of the result
        packages: names of the Python packages
        max_pages: number of result pages to read at most for each package, all when None

    Returns:
        the repositories without repetition

    Raises:
        IncompleteDependentsError: If a request fails, also after some waiting, or the user stops the search.
    """
    found: dict[str, Dependent] = {}
    seen: set[str] = set()
    try:
        for package in packages:
            for items in _search_files(requester, package, max_pages):
                new = sorted(_find_users(items, package) - seen)
                if not new:
                    continue
                found.update((item.repository.lower(), item) for item in _fetch_repositories(requester, new))
                seen.update(new)
    except KeyboardInterrupt as error:
        raise IncompleteDependentsError(STOPPED_BY_USER, _without(found, repo_name)) from error
    except (GithubException, RequestException, JSONDecodeError) as error:
        raise IncompleteDependentsError(f"{SEARCH_NAME}: {_name(error)}", _without(found, repo_name)) from error
    except (KeyError, TypeError, AttributeError, MetricsError) as error:
        reason = f"{SEARCH_NAME}: an answer has an unknown layout"
        raise IncompleteDependentsError(reason, _without(found, repo_name)) from error
    return _without(found, repo_name)


def _without(found: dict[str, Dependent], repo_name: str) -> list[Dependent]:
    """Leave out the project itself, which may require its own package for its extras."""
    return [item for name, item in found.items() if name != repo_name.lower()]
