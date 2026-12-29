"""Check reading and reporting of the repositories that depend on a project."""

from pathlib import Path
from unittest import mock

import pandas as pd
import pytest

from repo_stats.cli import dependents
from repo_stats.metrics.common import MetricsError
from repo_stats.metrics.sources import HttpStatusError

#: a real page of package dependents, cut down to two repositories and one package without a repository
PAGE = (Path(__file__).parent / "fixtures" / "dependents-page.html").read_text(encoding="utf-8")
NEXT_LINK = "https://github.com/o/r/network/dependents?dependent_type=PACKAGE&dependents_after=Mg"
NEXT_HREF = f'href="{NEXT_LINK}"'.replace("&", "&amp;")
LAST_PAGE = PAGE.replace(NEXT_HREF, "").replace("small/tool", "other/lib")
EMPTY_PAGE = '<h2 class="blankslate-heading">We haven’t found any dependents for this repository yet.</h2>'
NO_REPOSITORY_PAGE = (
    '<div class="Box-row"><img alt="@ghost"></div><div data-test-selector="pagination"><button>Next</button></div>'
)


def _saved(folder: Path, name: str = "package") -> dict:
    """Read the exported table of the repository `o/r`."""
    return pd.read_csv(folder / f"github_o-r_dependents_{name}.csv").to_dict("list")


@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_pages_are_joined_into_one_table_by_stars(get, sleep, tmp_path, capsys):
    """The CSV holds each repository once, the most starred first; `min_stars` filters only the printed table."""
    get.side_effect = [PAGE.encode(), LAST_PAGE.encode()]
    dependents("o/r", output_path=str(tmp_path), type="package", min_stars=10)

    urls = [call.args[1] for call in get.call_args_list]
    assert urls == ["https://github.com/o/r/network/dependents?dependent_type=PACKAGE", NEXT_LINK]
    assert _saved(tmp_path) == {
        "repository": ["big/app", "other/lib", "small/tool"],
        "stars": [1234, 7, 7],
        "forks": [56, 0, 0],
    }
    printed = capsys.readouterr().out
    assert "Package dependents of o/r: 1 of 3 with at least 10 stars" in printed
    assert "[big/app](https://github.com/big/app)" in printed
    assert "other/lib" not in printed


@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_all_pages_are_read_by_default(get, sleep, tmp_path, caplog):
    """A long list is read to its end without any option."""
    pages = [PAGE.replace("after=Mg", f"after={number}").replace("small/tool", f"o/r{number}") for number in range(40)]
    get.side_effect = [page.encode() for page in (*pages, LAST_PAGE)]
    dependents("o/r", output_path=str(tmp_path), type="package")
    assert len(_saved(tmp_path)["repository"]) == 42
    assert "--max_pages" not in caplog.text


@pytest.mark.parametrize(
    ("page", "is_cut"), [pytest.param(PAGE, True, id="more-pages"), pytest.param(LAST_PAGE, False, id="last-page")]
)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_list_cut_by_page_limit_is_reported(get, page, is_cut, tmp_path, caplog):
    """Only a list with pages left to read comes with the hint to read more."""
    get.return_value = page.encode()
    dependents("o/r", output_path=str(tmp_path), type="package", max_pages=1)
    assert get.call_count == 1
    assert ("--max_pages" in caplog.text) is is_cut


@pytest.mark.parametrize(
    ("total", "warning"),
    [
        pytest.param("6,792", "counts 6,792 package dependents, but its pages list 3 entries from 2", id="more"),
        pytest.param("2", None, id="equal"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_total_above_saved_list_is_reported(get, total, warning, tmp_path, caplog):
    """A list shorter than the total on the page of GitHub does not pass for all dependents."""
    tabs = "".join(
        f'<a href="/o/r/network/dependents?dependent_type={name}"><svg></svg>\n {count}\n {label}\n</a>'
        for name, count, label in (("REPOSITORY", "9,999", "Repositories"), ("PACKAGE", total, "Packages"))
    )
    get.return_value = LAST_PAGE.replace('<div class="Box">', f'<div class="Box">{tabs}').encode()
    dependents("o/r", output_path=str(tmp_path), type="package")
    assert [record.message for record in caplog.records if "GitHub counts" in record.message] == (
        [f"GitHub {warning} repositories."] if warning else []
    )


@pytest.mark.parametrize(
    ("stop", "reason"),
    [
        pytest.param([KeyboardInterrupt()], "stopped by the user", id="ctrl-c"),
        pytest.param([HttpStatusError(429, "page")] * 4, "HTTP 429", id="request-limit"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_run_ended_early_saves_pages_read_so_far(get, sleep, stop, reason, tmp_path):
    """What was read is kept in its own file, which cannot pass for a complete list."""
    get.side_effect = [PAGE.encode(), *stop]
    with pytest.raises(SystemExit, match=f"2 read so far are in .*{reason}"):
        dependents("o/r", output_path=str(tmp_path), type="package")
    assert _saved(tmp_path, "package_partial")["repository"] == ["big/app", "small/tool"]
    assert not (tmp_path / "github_o-r_dependents_package.csv").exists()


@pytest.mark.parametrize(
    "page",
    [pytest.param(EMPTY_PAGE, id="no-dependents"), pytest.param(NO_REPOSITORY_PAGE, id="only-without-repository")],
)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_project_without_dependents_loses_outdated_table(get, page, tmp_path, caplog):
    """An empty list is no error, and the table of an earlier run does not pass for a current one."""
    outdated = tmp_path / "github_o-r_dependents_repository.csv"
    outdated.touch()
    get.return_value = page.encode()
    dependents("o/r", output_path=str(tmp_path))
    assert "No repository dependents of o/r" in caplog.text
    assert not outdated.exists()


@pytest.mark.parametrize("error", [HttpStatusError(429, "page"), HttpStatusError(502, "page"), MetricsError("timeout")])
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_temporary_failure_is_tried_again_after_wait(get, sleep, error, tmp_path):
    """A request limit, a server error or a lost connection costs a wait, not the run."""
    get.side_effect = [error, LAST_PAGE.encode()]
    dependents("o/r", output_path=str(tmp_path))
    sleep.assert_called_once_with(10)
    assert _saved(tmp_path, "repository")["repository"] == ["big/app", "other/lib"]


@pytest.mark.parametrize(
    ("pages", "requests", "reason"),
    [
        pytest.param([HttpStatusError(404, "page")], 1, "HTTP 404", id="missing-repository"),
        pytest.param([PAGE, *[HttpStatusError(429, "page")] * 4], 5, "HTTP 429", id="limit-on-later-page"),
        pytest.param(["<html>Sign in</html>"], 1, "unknown layout", id="other-page"),
        pytest.param(['<h2 class="blankslate-heading">Error</h2>'], 1, "unknown layout", id="error-page"),
        pytest.param([PAGE.replace("dg-repo-pkg-", "", 1)], 1, "unknown layout", id="one-unknown-row"),
        pytest.param([LAST_PAGE.replace("Next", "More")], 1, "unknown layout", id="new-pagination"),
        pytest.param([PAGE[: PAGE.index("Previous")]], 1, "unknown layout", id="cut-off-page"),
        pytest.param([PAGE.replace("octicon-star", "icon")], 1, "cannot be read", id="new-icons"),
        pytest.param([PAGE.replace("1,234", "1.2k")], 1, "cannot be read", id="rounded-number"),
        pytest.param([PAGE.replace("1,234", "")], 1, "cannot be read", id="missing-number"),
        pytest.param([PAGE.replace("//github.com/o/r", "//example.com/o/r")], 1, "another list", id="other-site"),
        pytest.param([PAGE.replace("type=PACKAGE", "type=REPOSITORY")], 1, "another list", id="other-type"),
        pytest.param([PAGE, PAGE], 2, "in a circle", id="repeated-link"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_unreadable_page_keeps_earlier_table(get, sleep, pages, requests, reason, tmp_path):
    """The run ends with the reason, and no partial or empty list replaces the table of an earlier run."""
    get.return_value = LAST_PAGE.encode()
    dependents("o/r", output_path=str(tmp_path), type="package")
    before = _saved(tmp_path)

    get.reset_mock()
    get.side_effect = [page.encode() if isinstance(page, str) else page for page in pages]
    with pytest.raises(SystemExit, match=reason):
        dependents("o/r", output_path=str(tmp_path), type="package")
    assert get.call_count == requests
    assert _saved(tmp_path) == before
