"""Check the search of public code for repositories that depend on a project."""

import json
from pathlib import Path
from unittest import mock

import pandas as pd
import pytest
from github import GithubException, RateLimitExceededException
from requests.exceptions import ConnectionError as RequestsConnectionError

from repo_stats.cli import dependents
from repo_stats.hosts.code_search import is_required
from repo_stats.hosts.dependents import Dependent, DependentsList
from repo_stats.metrics.common import MetricsError

GITHUB_LIST = DependentsList([Dependent("big/app", 1234, 56)], is_complete=True)
PACKAGES = [{"name": "My-Tool", "ecosystem": name} for name in ("pypi", "conda", "npm")]

#: the other two sources give one entry and none, so that a test sees what the search adds
with_other_sources = mock.patch.multiple(
    "repo_stats.cli",
    fetch_indexed_dependents=mock.Mock(return_value=[]),
    fetch_python_packages=mock.Mock(return_value=["my-tool"]),
)
with_github_list = mock.patch(
    "repo_stats.hosts.github.fetch_dependents", autospec=True, side_effect=lambda *_: GITHUB_LIST
)
without_waiting = mock.patch("repo_stats.hosts.code_search.time.sleep", autospec=True)
with_answers = mock.patch("github.Requester.Requester.requestJsonAndCheck", autospec=True)


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    """Give the run a token, so that it never asks the `gh` command."""
    monkeypatch.setenv("GH_API_TOKEN", "test-token")


def _hit(name: str, line: str = "my-tool>=1", private: bool = False) -> dict:
    """One file with a match, as the search returns it."""
    return {
        "path": "requirements.txt",
        "repository": {"node_id": f"id:{name}", "full_name": name, "private": private},
        "text_matches": [{"fragment": f"numpy\n{line}\n"}],
    }


def _answer(hits: list[dict], total: int | None = None):
    """Answer the searches for `requirements*.txt` with these hits, all others with none, and look up repositories."""

    def respond(_, verb, url, parameters=None, headers=None, input=None):
        if verb == "POST":
            names = [node_id.removeprefix("id:") for node_id in input["variables"]["ids"]]
            nodes = [{"nameWithOwner": name, "stargazerCount": 50, "forkCount": 5} for name in names]
            return {}, {"data": {"nodes": [None if "gone/" in node["nameWithOwner"] else node for node in nodes]}}
        is_first = '"my-tool" filename:requirements' in parameters["q"] and parameters["page"] == 1
        items = hits if is_first else []
        return {}, {"total_count": len(items) if total is None else total, "items": items}

    return respond


def _searches(request: mock.Mock) -> list[dict]:
    """Parameters of the searches that were sent."""
    return [call.kwargs["parameters"] for call in request.call_args_list if call.args[1] == "GET"]


def _saved(folder: Path, name: str = "repository") -> dict[str, str]:
    """Read the sources of the exported repositories."""
    table = pd.read_csv(folder / f"github_o-r_dependents_{name}.csv")
    return dict(zip(table["repository"], table["source"], strict=True))


@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_code_search_adds_public_repositories(listed, request, sleep, tmp_path):
    """Only existing public repositories that require the package are added, with their stars and forks."""
    request.side_effect = _answer(
        [
            _hit("Big/App"),
            _hit("new/one"),
            _hit("new/one"),
            _hit("only/comment", line="# my-tool"),
            _hit("my/secret", private=True),
            _hit("gone/away"),
            _hit("O/R"),
        ]
    )
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert _saved(tmp_path) == {"big/app": "GitHub + code search", "new/one": "code search"}
    table = pd.read_csv(tmp_path / "github_o-r_dependents_repository.csv", index_col="repository")
    assert table.loc["new/one", ["stars", "forks"]].tolist() == [50, 5]
    assert table.loc["big/app", ["stars", "forks"]].tolist() == [1234, 56]
    assert any('"my_tool"' in search["q"] for search in _searches(request))


@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_large_search_is_split_by_file_size(listed, request, sleep, tmp_path):
    """No file size is left out or searched twice when one search has more results than GitHub shows."""

    def respond(_, verb, url, parameters=None, headers=None, input=None):
        smallest, largest = map(int, parameters["q"].rpartition("size:")[2].split(".."))
        total = 1500 if largest - smallest > 100_000 else 250
        return {}, {"total_count": total, "items": []}

    request.side_effect = respond
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    files = '"my-tool" filename:setup.py size:'
    pages = [
        (*map(int, search["q"].removeprefix(files).split("..")), search["page"])
        for search in _searches(request)
        if search["q"].startswith(files)
    ]
    read = sorted({(smallest, largest) for smallest, largest, page in pages if page == 3})
    assert len(read) > 1
    assert read[0][0] == 0
    assert read[-1][1] == 384 * 1024
    assert all(before[1] + 1 == after[0] for before, after in zip(read, read[1:], strict=False))
    assert max(page for *_, page in pages) == 3


@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_files_of_same_size_are_read_as_far_as_shown(listed, request, sleep, tmp_path, caplog):
    """Copies of one file cannot be split by size, so the run reads the first 1,000 and says so."""

    def respond(_, verb, url, parameters=None, headers=None, input=None):
        smallest, largest = map(int, parameters["q"].rpartition("size:")[2].split(".."))
        is_copied = parameters["q"].startswith('"my-tool" filename:setup.py') and smallest <= 5985 <= largest
        return {}, {"total_count": 3936 if is_copied else 0, "items": []}

    request.side_effect = respond
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    copies = [search["page"] for search in _searches(request) if search["q"].endswith("size:5985..5985")]
    assert copies == list(range(1, 11))
    assert caplog.text.count("GitHub shows only 1000 of 3936 files") == 1


@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_page_limit_covers_code_search(listed, request, sleep, tmp_path, caplog):
    """A limited run stops after that many searches and says that there may be more."""
    request.side_effect = _answer([_hit("new/one")], total=250)
    dependents("o/r", output_path=str(tmp_path), code_search=True, max_pages=2)
    assert len(_searches(request)) == 2
    assert "new/one" in _saved(tmp_path)
    assert "Reached --max_pages, the code search may find more uses of my-tool" in caplog.text


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        pytest.param(GithubException(422, {"message": "private-text"}), "HTTP 422", id="refused"),
        pytest.param(RequestsConnectionError("private-text"), "ConnectionError", id="no-connection"),
        pytest.param(({}, {"message": "private-text"}), "unknown layout", id="other-answer"),
    ],
)
@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_failed_search_keeps_what_was_found(listed, request, sleep, failure, reason, tmp_path, caplog):
    """The table has all sources up to the failure, and the warning does not repeat the answer."""
    answer = _answer([_hit("new/one")])

    def respond(*args, **kwargs):
        if "setup.py" not in kwargs.get("parameters", {}).get("q", ""):
            return answer(*args, **kwargs)
        if isinstance(failure, Exception):
            raise failure
        return failure

    request.side_effect = respond
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert _saved(tmp_path) == {"big/app": "GitHub", "new/one": "code search"}
    assert f"some of its dependents are missing: {reason}" in caplog.text.replace("an answer has an ", "")
    assert "private-text" not in caplog.text


@pytest.mark.parametrize(
    ("stop_at", "saved"),
    [
        pytest.param("requirements", ["big/app"], id="before-first-result"),
        pytest.param("setup.py", ["big/app", "new/one"], id="after-some-results"),
    ],
)
@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_stopped_search_saves_all_sources(listed, request, sleep, stop_at, saved, tmp_path):
    """Ctrl+C in the last and longest step does not lose the lists that were read before."""
    answer = _answer([_hit("new/one")])

    def respond(*args, **kwargs):
        if stop_at in kwargs.get("parameters", {}).get("q", ""):
            raise KeyboardInterrupt
        return answer(*args, **kwargs)

    request.side_effect = respond
    with pytest.raises(SystemExit, match=f"the {len(saved)} read so far"):
        dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert list(_saved(tmp_path, "repository_partial")) == saved


@pytest.mark.parametrize("verb", [pytest.param("GET", id="search"), pytest.param("POST", id="lookup")])
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(RateLimitExceededException(403), id="limit-used-by-other-program"),
        pytest.param(RequestsConnectionError(), id="gap-in-network"),
    ],
)
@without_waiting
@with_answers
@with_github_list
@with_other_sources
def test_temporary_failure_is_waited_out(listed, request, sleep, failure, verb, tmp_path, caplog):
    """A long search goes on after two failures, with more than a minute of waiting between them."""
    answer = _answer([_hit("new/one")])
    failures = [failure] * 2

    def respond(*args, **kwargs):
        if args[1] == verb and failures:
            raise failures.pop()
        return answer(*args, **kwargs)

    request.side_effect = respond
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert "new/one" in _saved(tmp_path)
    assert "ended early" not in caplog.text
    assert [call.args[0] for call in sleep.call_args_list if call.args[0] >= 10] == [10, 61]


@pytest.mark.parametrize(
    ("packages", "searched"),
    [
        pytest.param([json.dumps(PACKAGES).encode(), b"[]"], True, id="python-packages"),
        pytest.param([json.dumps(PACKAGES[2:]).encode(), b"[]"], False, id="only-npm"),
        pytest.param([b"[]"], False, id="none"),
        pytest.param([b'[{"id": 1}]'], False, id="other-fields"),
        pytest.param([MetricsError("no answer")] * 3, False, id="no-answer"),
    ],
)
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
@with_answers
@with_github_list
@mock.patch("repo_stats.cli.fetch_indexed_dependents", new=mock.Mock(return_value=[]))
def test_package_names_come_from_index(listed, request, get, sleep, packages, searched, tmp_path, caplog):
    """Each Python package is searched once; without one, the run goes on and says that there was no search."""
    get.side_effect = packages
    request.side_effect = _answer([_hit("new/one")])
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert ("new/one" in _saved(tmp_path)) is searched
    assert ("no code search" in caplog.text) is not searched
    assert len([search for search in _searches(request) if '"my-tool" filename:setup.py' in search["q"]]) == searched


@pytest.mark.parametrize(
    ("options", "message"),
    [
        pytest.param({}, "needs a GitHub token", id="no-token"),
        pytest.param({"type": "package"}, "finds repositories only", id="packages"),
    ],
)
@mock.patch("repo_stats.hosts.github.shutil.which", autospec=True, return_value=None)
@with_github_list
@with_other_sources
def test_unusable_search_is_refused_before_reading(read, which, options, message, tmp_path, monkeypatch):
    """The user learns about it at once, not after minutes of reading the other sources."""
    for name in ("GH_API_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match=message):
        dependents("o/r", output_path=str(tmp_path), code_search=True, **options)
    read.assert_not_called()


@pytest.mark.parametrize(
    ("path", "fragment", "expected"),
    [
        pytest.param("requirements.txt", "My_Tool", True, id="other-spelling"),
        pytest.param("requirements.txt", "my-tool[all] ~= 1.0 ; python_version > '3'", True, id="extras-and-marker"),
        pytest.param("requirements.txt", "my-tool @ git+https://x.y/z", True, id="address"),
        pytest.param("requirements.txt", "x  # via my-tool", False, id="trailing-comment"),
        pytest.param("requirements.txt", "types-my-tool\nmy-tool-extra", False, id="longer-names"),
        pytest.param("environment.yml", "  - conda-forge::my-tool=1.2", True, id="conda-channel"),
        pytest.param("setup.cfg", "[mypy-my-tool.*]", False, id="checker-section"),
        pytest.param("setup.py", "extras_require={'cli': ['my-tool']}", True, id="setup-list"),
        pytest.param("setup.py", "import my_tool\nname='my-tool'", False, id="setup-import-and-name"),
        pytest.param("pyproject.toml", 'my-tool = {version = "1"}', True, id="poetry-table"),
        pytest.param("pyproject.toml", 'my-tool = "^1.2"', True, id="poetry-version"),
        pytest.param("pyproject.toml", 'my-tool = "pkg.cli:main"', False, id="script"),
        pytest.param("pyproject.toml", 'known-first-party = ["my_tool"]', False, id="sorter-setting"),
        pytest.param("pyproject.toml", '    "my_tool", "my_tool.*",', False, id="checker-modules"),
        pytest.param("Pipfile", 'my-tool = "*"', True, id="pipfile"),
    ],
)
def test_requirement_is_told_from_other_mentions(path, fragment, expected):
    """Only a line that requires the package counts."""
    assert is_required("my-tool", path, f"numpy\n{fragment}\n") is expected
