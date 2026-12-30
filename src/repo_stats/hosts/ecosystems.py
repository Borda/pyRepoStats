"""Reader of ecosyste.ms, a public index that also knows dependents which GitHub does not list."""

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import replace
from itertools import chain, count
from urllib.parse import quote, urlencode

from tqdm import tqdm

from repo_stats.hosts.dependents import (
    GITHUB_WEB,
    STOPPED_BY_USER,
    Dependent,
    IncompleteDependentsError,
    request_page,
)
from repo_stats.metrics.common import MetricsError, check_number, check_repository
from repo_stats.metrics.sources import Requester

INDEX_NAME = "ecosyste.ms"
PACKAGES_API = "https://packages.ecosyste.ms/api/v1"
REPOSITORIES_API = "https://repos.ecosyste.ms/api/v1"
#: Waits in seconds before a failed page is requested again, short because the run can do without the index
_RETRY_WAITS = (10, 30)
#: entries per page, so that a page stays below the size limit of a response; the lookup asks for short records
_LOOKUP_SIZE = 1000
_PACKAGES_SIZE = 100
_REPOSITORIES_SIZE = 500


def _read_list(requester: Requester, url: str, page_size: int, max_pages: int | None, **query: str) -> Iterator[dict]:
    """Read one list page by page."""
    previous = None
    pages = count(1) if max_pages is None else range(1, max_pages + 1)
    for number in tqdm(pages, desc=f"Fetching from {INDEX_NAME}", unit="page"):
        page_url = f"{url}?{urlencode({**query, 'per_page': page_size, 'page': number})}"
        try:
            page = json.loads(request_page(requester, page_url, accept="application/json", waits=_RETRY_WAITS))
        except ValueError as error:
            raise MetricsError(f"invalid JSON from {url}") from error
        if not isinstance(page, list) or (page and page == previous):
            raise MetricsError(f"unexpected answer from {url}")
        if not page:
            return
        yield from page
        previous = page
    logging.warning("Reached --max_pages, %s may list more: %s", INDEX_NAME, url)


def _list_dependents(requester: Requester, package: dict, dependent_type: str, max_pages: int | None) -> Iterator[dict]:
    """Read the repositories that depend on one package, or those of the packages that do."""
    name = quote(package["name"], safe="")
    if dependent_type == "repository":
        url = f"{REPOSITORIES_API}/usage/{quote(package['ecosystem'], safe='')}/{name}/dependent_repositories"
        return _read_list(requester, url, _REPOSITORIES_SIZE, max_pages)
    registry = quote(package["registry"]["name"], safe="")
    url = f"{PACKAGES_API}/registries/{registry}/packages/{name}/dependent_packages"
    rows = _read_list(requester, url, _PACKAGES_SIZE, max_pages)
    return (row["repo_metadata"] for row in rows if row["repo_metadata"])  # a package may have no repository


def _list_packages(requester: Requester, repo_name: str) -> Iterator[dict]:
    """Find the packages that name the repository as their source."""
    url = f"{PACKAGES_API}/packages/lookup"
    source_url = f"{GITHUB_WEB}/{check_repository(repo_name)}"
    return _read_list(requester, url, _LOOKUP_SIZE, None, repository_url=source_url, compact="true")


def fetch_python_packages(repo_name: str) -> list[str]:
    """Read the names of the Python packages that name the repository as their source.

    Args:
        repo_name: GitHub repository as `owner/name`

    Returns:
        the names, each once, also when PyPI and conda both have the package or write `-` and `_` differently

    Raises:
        MetricsError: If the index cannot be read.
    """
    try:
        names = {
            re.sub(r"[-_.]+", "-", package["name"].lower()): package["name"].lower()
            for package in _list_packages(Requester(), repo_name)
            if package["ecosystem"] in ("pypi", "conda")
        }
    except (KeyError, TypeError, AttributeError) as error:
        raise MetricsError(f"an answer of {INDEX_NAME} has an unknown layout") from error
    return sorted(names.values())


def fetch_indexed_dependents(repo_name: str, dependent_type: str, max_pages: int | None) -> list[Dependent]:
    """Read the dependents of all packages that name the repository as their source.

    Args:
        repo_name: GitHub repository as `owner/name`
        dependent_type: `repository` or `package`
        max_pages: number of pages to read at most for each package, all when None

    Returns:
        the repositories on GitHub without repetition; some may be renamed or deleted since the index saw them

    Raises:
        MetricsError: If the index cannot be read.
        IncompleteDependentsError: If the user stops the run.
    """
    requester = Requester()
    count_key = "dependent_repos_count" if dependent_type == "repository" else "dependent_packages_count"
    found: dict[str, Dependent] = {}
    try:
        for package in _list_packages(requester, repo_name):
            if not package[count_key]:
                continue
            logging.info("Reading dependents of the %s package %s", package["ecosystem"], package["name"])
            for row in _list_dependents(requester, package, dependent_type, max_pages):
                if not row["html_url"].startswith(f"{GITHUB_WEB}/"):
                    continue
                name = check_repository(row["full_name"])
                found[name.lower()] = Dependent(
                    repository=name,
                    stars=check_number(row["stargazers_count"], "stars"),
                    forks=check_number(row["forks_count"], "forks"),
                    source=INDEX_NAME,
                )
    except (KeyError, TypeError, AttributeError) as error:
        raise MetricsError(f"an answer of {INDEX_NAME} has an unknown layout") from error
    except KeyboardInterrupt as error:
        raise IncompleteDependentsError(STOPPED_BY_USER, list(found.values())) from error
    return list(found.values())


def combine_dependents(*sources: list[Dependent]) -> list[Dependent]:
    """Join the lists of several sources; the numbers of the first one that has the repository win.

    >>> listed = [Dependent("a/a", 5, 1), Dependent("b/b", 0, 0)]
    >>> indexed = [Dependent("A/a", 3, 1, "ecosyste.ms"), Dependent("c/c", 2, 0, "ecosyste.ms")]
    >>> [(item.repository, item.stars, item.source) for item in combine_dependents(listed, indexed)]
    [('a/a', 5, 'GitHub + ecosyste.ms'), ('b/b', 0, 'GitHub'), ('c/c', 2, 'ecosyste.ms')]
    """
    joined: dict[str, Dependent] = {}
    for item in chain(*sources):
        known = joined.setdefault(item.repository.lower(), item)
        if known is not item:
            joined[item.repository.lower()] = replace(known, source=f"{known.source} + {item.source}")
    return list(joined.values())
