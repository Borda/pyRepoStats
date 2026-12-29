"""Check fetching, caching and reporting of the repositories that depend on a project."""

import json
import shutil
from pathlib import Path
from unittest import mock

import pandas as pd
import pytest

from repo_stats.cli import analyze, fetch_repo_dependents
from repo_stats.hosts import GitHub
from repo_stats.metrics.common import MetricsError
from repo_stats.metrics.sources import HttpStatusError

FIXTURES = Path(__file__).parent / "fixtures"
#: a real page of package dependents, cut down to two repositories and one package without a repository
PAGE = (FIXTURES / "dependents-page.html").read_text(encoding="utf-8")
NEXT_LINK = "https://github.com/o/r/network/dependents?dependent_type=PACKAGE&dependents_after=Mg"
LAST_PAGE = PAGE.replace(f'href="{NEXT_LINK}"'.replace("&", "&amp;"), "").replace("small/tool", "other/lib")
EMPTY_PAGE = '<h2 class="blankslate-heading">We haven’t found any dependents for this repository yet.</h2>'
NO_REPOSITORY_PAGE = '<img alt="@ghost"><div data-test-selector="pagination"><button>Next</button></div>'


def _cache(folder: Path) -> dict:
    """Read the stored cache of the repository `o/r`."""
    return json.loads((folder / "dump-github_o-r.json").read_text(encoding="utf-8"))


@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_fetch_follows_pages_and_stores_each_repository_once(get, sleep, tmp_path):
    """All pages end up in the cache, with exact numbers and without the package that has no repository."""
    get.side_effect = [PAGE.encode(), LAST_PAGE.encode()]
    fetch_repo_dependents("o/r", output_path=str(tmp_path), dependent_type="package")

    urls = [call.args[1] for call in get.call_args_list]
    assert urls == ["https://github.com/o/r/network/dependents?dependent_type=PACKAGE", NEXT_LINK]
    stored = _cache(tmp_path)["dependents"]["package"]
    assert stored["is_complete"] is True
    assert stored["items"] == [
        {"repository": "small/tool", "stars": 7, "forks": 0},
        {"repository": "big/app", "stars": 1234, "forks": 56},
        {"repository": "other/lib", "stars": 7, "forks": 0},
    ]


@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_page_limit_marks_list_as_incomplete(get, tmp_path, caplog):
    """A list cut by the page limit is never presented as the whole one."""
    get.return_value = PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path), max_pages=1)
    assert get.call_count == 1
    assert "--max_pages" in caplog.text
    assert _cache(tmp_path)["dependents"]["repository"]["is_complete"] is False

    caplog.clear()
    analyze("o/r", output_path=str(tmp_path), dependents="repository")
    assert "not complete" in caplog.text


@pytest.mark.parametrize(
    "page",
    [pytest.param(EMPTY_PAGE, id="no-dependents"), pytest.param(NO_REPOSITORY_PAGE, id="only-without-repository")],
)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_list_without_repositories_is_complete_and_empty(get, tmp_path, page):
    """A project without dependents gets an empty list, and its outdated table goes away."""
    outdated = tmp_path / "github_o-r_dependents_repository.csv"
    outdated.touch()
    get.return_value = page.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    stored = _cache(tmp_path)["dependents"]["repository"]
    assert (stored["items"], stored["is_complete"]) == ([], True)

    analyze("o/r", output_path=str(tmp_path), dependents="repository")
    assert not outdated.exists()


@pytest.mark.parametrize("error", [HttpStatusError(429, "page"), HttpStatusError(502, "page"), MetricsError("timeout")])
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_temporary_failure_is_tried_again_after_wait(get, sleep, tmp_path, error):
    """A request limit, a server error or a lost connection costs a wait, not the run."""
    get.side_effect = [error, LAST_PAGE.encode()]
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    sleep.assert_called_once_with(10)
    assert len(_cache(tmp_path)["dependents"]["repository"]["items"]) == 2


@pytest.mark.parametrize(
    ("pages", "requests", "reason"),
    [
        pytest.param([HttpStatusError(404, "page")], 1, "HTTP 404", id="missing-repository"),
        pytest.param([PAGE.encode(), *[HttpStatusError(429, "page")] * 4], 5, "HTTP 429", id="limit-on-later-page"),
        pytest.param([b"<html>Sign in</html>"], 1, "unknown layout", id="other-page"),
        pytest.param([PAGE.replace("dg-repo-pkg-", "").replace("@ghost", "").encode()], 1, "layout", id="new-rows"),
        pytest.param([PAGE.replace("octicon-star", "icon").encode()], 1, "cannot be read", id="new-icons"),
        pytest.param([PAGE.replace("1,234", "1.2k").encode()], 1, "cannot be read", id="rounded-number"),
        pytest.param([PAGE.replace("//github.com/o/r", "//example.com").encode()], 1, "another site", id="other-site"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_failed_fetch_keeps_previous_list(get, sleep, tmp_path, pages, requests, reason):
    """An unreadable page ends the run with its reason; no partial or empty list replaces the stored one."""
    get.return_value = LAST_PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    before = _cache(tmp_path)

    get.reset_mock()
    get.side_effect = pages
    with pytest.raises(SystemExit, match=reason):
        fetch_repo_dependents("o/r", output_path=str(tmp_path))
    assert get.call_count == requests
    assert _cache(tmp_path) == before


@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_fetch_keeps_scraped_data_and_date(get, tmp_path):
    """Issues and pull requests stay in the cache with the date and version of their own scrape."""
    cache = tmp_path / "dump-github_o-r.json"
    shutil.copy(FIXTURES / "dump-github_Borda-pyRepoStats.json", cache)
    before = _cache(tmp_path)
    get.return_value = LAST_PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    after = _cache(tmp_path)
    assert after["raw_tickets"] == before["raw_tickets"]
    assert (after["version"], after["updated_at"]) == (before["version"], before["updated_at"])


@mock.patch.object(GitHub, "_fetch_info", autospec=True, return_value=[])
@mock.patch.object(GitHub, "_fetch_overview", autospec=True, return_value=[])
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_scrape_keeps_dependents(get, overview, info, tmp_path):
    """A later scrape does not drop the fetched dependents."""
    get.return_value = LAST_PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    before = _cache(tmp_path)["dependents"]
    GitHub("o/r", output_path=str(tmp_path), resolve_auth=False).fetch_data()
    assert _cache(tmp_path)["dependents"] == before


@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_report_needs_no_scrape_and_filters_only_printed_table(get, tmp_path, capsys):
    """The table shows the most starred first and hides small ones, while the CSV keeps all of them."""
    get.return_value = LAST_PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path), dependent_type="all")
    analyze("o/r", output_path=str(tmp_path), dependents="all", min_stars=10)

    printed = capsys.readouterr().out
    assert "[big/app](https://github.com/big/app)" in printed
    assert "other/lib" not in printed
    for name in ("repository", "package"):
        table = pd.read_csv(tmp_path / f"github_o-r_dependents_{name}.csv")
        assert table.to_dict("list") == {"repository": ["big/app", "other/lib"], "stars": [1234, 7], "forks": [56, 0]}


@pytest.mark.parametrize(
    ("options", "command"),
    [
        pytest.param({"dependents": "all"}, "fetch_repo_dependents o/r --dependent_type all", id="other-type-missing"),
        pytest.param({"dependents": "repository", "users_summary": ["all opened"]}, "scrape o/r", id="no-tickets"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_report_names_command_for_missing_data(get, tmp_path, options, command):
    """Data that was never fetched ends the run with the command that fetches it."""
    get.return_value = LAST_PAGE.encode()
    fetch_repo_dependents("o/r", output_path=str(tmp_path))
    with pytest.raises(SystemExit, match=command):
        analyze("o/r", output_path=str(tmp_path), **options)
