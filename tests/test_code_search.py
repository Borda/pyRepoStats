"""Check the search of public code for repositories that depend on a project."""

import json
import re
from json import JSONDecodeError
from pathlib import Path, PurePosixPath
from unittest import mock

import pandas as pd
import pytest
from github import BadCredentialsException, GithubException, RateLimitExceededException
from requests.exceptions import ConnectionError as RequestsConnectionError

from repo_stats.__main__ import cli_main
from repo_stats.cli import dependents
from repo_stats.hosts.code_search import is_required
from repo_stats.hosts.dependents import Dependent, DependentsList
from repo_stats.metrics.common import MetricsError

INDEXED = [Dependent("Big/App", 1, 1, "ecosyste.ms"), Dependent("new/one", 2, 2, "ecosyste.ms")]

with_index = mock.patch("repo_stats.cli.fetch_indexed_dependents", new=mock.Mock(return_value=INDEXED))
with_packages = mock.patch("repo_stats.cli.fetch_python_packages", new=mock.Mock(return_value=["my-tool"]))
with_github_list = mock.patch(
    "repo_stats.hosts.github.fetch_dependents",
    new=mock.Mock(return_value=DependentsList([Dependent("big/app", 1234, 56)], is_complete=True)),
)
without_waiting = mock.patch("repo_stats.hosts.code_search.time.sleep", autospec=True)
with_api = mock.patch("github.Requester.Requester.requestJsonAndCheck", autospec=True)


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    """Give the run a token, so that it never asks the `gh` command."""
    monkeypatch.setenv("GH_API_TOKEN", "test-token")


class _Api:
    """Stand-in for the GitHub API that searches the given files like the real one, with its limits."""

    def __init__(self, *files: dict, failures: tuple = (), fail_at: str = "") -> None:
        """Hold the files, and what to raise or answer instead for requests that contain a text."""
        self.files = files
        self.failures = list(failures)
        self.fail_at = fail_at
        self.queries: list[str] = []

    def __call__(self, _, verb, url, parameters=None, headers=None, input=None):
        """Answer one request."""
        request = f"{verb} {url} {parameters}"
        if self.failures and self.fail_at in request:
            failure = self.failures.pop(0)
            if isinstance(failure, BaseException):
                raise failure
            return {}, failure
        if verb == "POST":
            return {}, self._look_up(input["query"], input["variables"]["ids"])
        if url == "/rate_limit":
            return {}, {"resources": {}, "rate": {}}
        self.queries.append(parameters["q"])
        return {}, self._search(parameters["q"], parameters["page"], parameters["per_page"], headers["Accept"])

    def _search(self, query: str, page: int, page_size: int, accept: str) -> dict:
        found = [file for file in self.files if self._matches(query, file)]
        shown = found[:1000][(page - 1) * page_size : page * page_size]
        items = [
            {
                "path": file["path"],
                "repository": {"node_id": f"id:{file['name']}", "private": file["private"]},
                **({"text_matches": [{"fragment": file["text"]}]} if "text-match" in accept else {}),
            }
            for file in shown
        ]
        return {"total_count": len(found), "incomplete_results": False, "items": items}

    @staticmethod
    def _matches(query: str, file: dict) -> bool:
        path = PurePosixPath(file["path"])
        smallest, largest = map(int, re.search(r"size:(\d+)\.\.(\d+)", query).groups())
        extensions = re.findall(r"(?<!-)extension:(\w+)", query)
        name, folder = re.search(r"filename:(\S+)", query), re.search(r"path:(\S+)", query)
        return (
            query.split('"')[1] in file["text"].lower()
            and smallest <= file["size"] <= largest
            and (not extensions or path.suffix[1:] in extensions)
            and path.suffix[1:] not in re.findall(r"-extension:(\w+)", query)
            and (not name or name[1] in path.name)
            and (not folder or folder[1] in path.parts[:-1])
        )

    def _look_up(self, query: str, node_ids: list[str]) -> dict:
        assert len(node_ids) <= 100
        nodes, errors = [], []
        for name in (node_id.removeprefix("id:") for node_id in node_ids):
            node = {"nameWithOwner": name, "isPrivate": "hidden/" in name, "stargazerCount": 50, "forkCount": 5}
            nodes.append({key: node[key] for key in node if key in query} if "gone/" not in name else None)
            errors += [{"type": "NOT_FOUND"}] if "gone/" in name else []
        return {"data": {"nodes": nodes}, **({"errors": errors} if errors else {})}


def _file(name: str, text: str = "my-tool>=1", path: str = "requirements.txt", size: int = 500, private: bool = False):
    """One file in a repository."""
    return {"name": name, "text": f"numpy\n{text}\n", "path": path, "size": size, "private": private}


def _saved(folder: Path, name: str = "repository") -> dict[str, str]:
    """Read the sources of the exported repositories."""
    table = pd.read_csv(folder / f"github_o-r_dependents_{name}.csv")
    return dict(zip(table["repository"], table["source"], strict=True))


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_three_sources_are_joined(request, sleep, tmp_path):
    """Each repository is saved once, with the numbers of the most current source and the names of all."""
    request.side_effect = _Api(_file("Big/App"), _file("new/one"), _file("other/one"))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    table = pd.read_csv(tmp_path / "github_o-r_dependents_repository.csv")
    assert table.values.tolist() == [
        ["big/app", 1234, 56, "GitHub + code search + ecosyste.ms"],
        ["new/one", 50, 5, "code search + ecosyste.ms"],
        ["other/one", 50, 5, "code search"],
    ]


@pytest.mark.parametrize(
    "file",
    [
        pytest.param({"text": "# my-tool"}, id="only-comment"),
        pytest.param({"private": True}, id="private"),
        pytest.param({"name": "hidden/later"}, id="private-since-search"),
        pytest.param({"name": "gone/away"}, id="deleted-since-search"),
        pytest.param({"name": "O/R"}, id="project-itself"),
        pytest.param({"path": "Pipfile.lock", "text": '"my-tool": {"version": "==1"}'}, id="lock-file"),
    ],
)
@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_file_that_makes_no_public_dependent(request, sleep, file, tmp_path, caplog):
    """Such a repository stays out, without an effect on the others."""
    request.side_effect = _Api(_file(**{"name": "not/wanted", **file}), _file("other/one"))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert set(_saved(tmp_path)) == {"big/app", "new/one", "other/one"}
    assert "did not give all" not in caplog.text


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_all_kinds_of_requirement_files_are_searched(request, sleep, tmp_path):
    """A project may state its requirements in any of these files, and write the name in two ways."""
    paths = {
        "requirements-dev.txt": "my_tool",
        "requirements/base.txt": "my-tool",
        "pyproject.toml": '"my-tool"',
        "setup.py": '"my-tool"',
        "setup.cfg": "my-tool",
        "environment.yml": "- my-tool",
        "environment.yaml": "- my-tool",
        "Pipfile": 'my-tool = "*"',
    }
    request.side_effect = _Api(*(_file(f"o/user{i}", text, path) for i, (path, text) in enumerate(paths.items())))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert {name for name in _saved(tmp_path) if name.startswith("o/")} == {f"o/user{i}" for i in range(len(paths))}


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_more_files_than_one_search_shows_are_all_found(request, sleep, tmp_path):
    """GitHub shows 1,000 results of a search, so the run splits it by file size and loses none."""
    request.side_effect = _Api(*(_file(f"o/user{number}", size=number * 3) for number in range(2500)))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert sum(name.startswith("o/user") for name in _saved(tmp_path)) == 2500


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_files_of_same_size_are_read_as_far_as_shown(request, sleep, tmp_path, caplog):
    """Copies of one file cannot be split by size, so the run reads the first 1,000 and says so."""
    request.side_effect = _Api(*(_file(f"o/user{number}") for number in range(1100)))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert sum(name.startswith("o/user") for name in _saved(tmp_path)) == 1000
    assert caplog.text.count("GitHub shows only 1000 of 1100 files") == 1


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_page_limit_covers_code_search(request, sleep, tmp_path, caplog):
    """A limited run stops after that many result pages and says that there may be more."""
    request.side_effect = api = _Api(*(_file(f"o/user{number}") for number in range(250)))
    dependents("o/r", output_path=str(tmp_path), code_search=True, max_pages=2)
    assert len(api.queries) == 2
    assert sum(name.startswith("o/user") for name in _saved(tmp_path)) == 200
    assert "Reached --max_pages, the code search may find more uses of my-tool" in caplog.text


@pytest.mark.parametrize(
    ("answer", "warning"),
    [
        pytest.param(
            {"total_count": 0, "incomplete_results": True, "items": []}, "GitHub ran out of time", id="search-timeout"
        ),
        pytest.param(
            {"data": {"nodes": [None]}, "errors": [{"type": "FORBIDDEN"}]}, "did not give all", id="refused-lookup"
        ),
    ],
)
@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_partial_answer_is_not_silent(request, sleep, answer, warning, tmp_path, caplog):
    """GitHub may leave something out without an error status."""
    fail_at = "POST" if "data" in answer else "/search/code"
    request.side_effect = _Api(_file("other/one"), failures=(answer,), fail_at=fail_at)
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert warning in caplog.text


@pytest.mark.parametrize(
    ("failures", "reason"),
    [
        pytest.param([GithubException(422, {"message": "private-text"})], "HTTP 422", id="refused"),
        pytest.param([RequestsConnectionError("private-text")] * 4, "ConnectionError", id="no-connection"),
        pytest.param([{"message": "private-text"}], "unknown layout", id="other-answer"),
        pytest.param([KeyboardInterrupt()], "stopped by the user", id="ctrl-c"),
    ],
)
@pytest.mark.parametrize(
    ("fail_at", "saved"),
    [
        pytest.param("/search/code", ["big/app", "new/one"], id="at-start"),
        pytest.param("setup.py", ["big/app", "other/one", "new/one"], id="after-some-results"),
    ],
)
@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_search_ended_early_saves_all_sources(request, sleep, fail_at, saved, failures, reason, tmp_path, caplog):
    """Nothing that was read is lost, the table of an earlier complete run stays, and the answer is not repeated."""
    earlier = tmp_path / "github_o-r_dependents_repository.csv"
    earlier.write_text("complete", encoding="utf-8")
    request.side_effect = api = _Api(_file("other/one"), failures=tuple(failures), fail_at=fail_at)
    with pytest.raises(SystemExit, match=f"the {len(saved)} read so far .*{reason}") as stop:
        dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert list(_saved(tmp_path, "repository_partial")) == saved
    assert earlier.read_text(encoding="utf-8") == "complete"
    assert not api.failures
    assert "private-text" not in caplog.text + str(stop.value)


@pytest.mark.parametrize("fail_at", [pytest.param("/search/code", id="search"), pytest.param("POST", id="lookup")])
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(RateLimitExceededException(403), id="limit-used-by-other-program"),
        pytest.param(GithubException(429), id="too-many-requests"),
        pytest.param(RequestsConnectionError(), id="gap-in-network"),
        pytest.param(JSONDecodeError("cut", "{", 1), id="cut-answer"),
    ],
)
@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_temporary_failure_is_waited_out(request, sleep, failure, fail_at, tmp_path):
    """A long search goes on after three failures in a row."""
    request.side_effect = _Api(_file("other/one"), failures=(failure,) * 3, fail_at=fail_at)
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert "other/one" in _saved(tmp_path)
    assert [call.args[0] for call in sleep.call_args_list if call.args[0] >= 10] == [10, 61, 120]


@without_waiting
@with_api
@with_github_list
@with_index
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
def test_each_python_package_of_index_is_searched_once(get, request, sleep, tmp_path):
    """PyPI and conda may write one name differently; packages of other languages have other files."""
    names = [("My-Tool", "pypi"), ("my_tool", "conda"), ("conda-only", "conda"), ("js-tool", "npm")]
    get.side_effect = [
        json.dumps([{"name": name, "ecosystem": ecosystem} for name, ecosystem in names]).encode(),
        b"[]",
    ]
    request.side_effect = api = _Api(_file("o/one"), _file("o/two", "conda-only"), _file("o/three", "js-tool"))
    dependents("o/r", output_path=str(tmp_path), code_search=True)
    assert {"o/one", "o/two"} == {name for name in _saved(tmp_path) if name.startswith("o/")}
    assert len(api.queries) == len(set(api.queries))


@pytest.mark.parametrize(
    ("options", "message"),
    [
        pytest.param({"token": ""}, "needs a GitHub token", id="no-token"),
        pytest.param({"type": "package"}, "finds repositories only", id="packages"),
        pytest.param(
            {"failure": BadCredentialsException(401)}, "cannot use the GitHub token: HTTP 401", id="old-token"
        ),
        pytest.param({"failure": RequestsConnectionError()}, "cannot reach GitHub", id="no-connection"),
        pytest.param({"index": MetricsError("no answer")}, "cannot read the package names", id="no-index"),
        pytest.param({"index": b'[{"id": 1}]'}, "cannot read the package names", id="other-index-answer"),
        pytest.param({"index": b"[]"}, "knows no Python package of o/r", id="no-package"),
    ],
)
@mock.patch("repo_stats.hosts.github.shutil.which", autospec=True, return_value=None)
@mock.patch("repo_stats.hosts.dependents.time.sleep", autospec=True)
@mock.patch("repo_stats.hosts.dependents.Requester.get", autospec=True)
@with_api
@mock.patch("repo_stats.hosts.github.fetch_dependents", autospec=True)
@with_index
def test_unusable_search_is_refused_before_reading(
    read, request, get, sleep, which, options, message, tmp_path, monkeypatch
):
    """The user learns about it at once, not after minutes of reading the other sources."""
    if "token" in options:
        for name in ("GH_API_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
            monkeypatch.delenv(name, raising=False)
    request.side_effect = _Api(failures=(options["failure"],) if "failure" in options else ())
    answer = options.get("index", b"[]")
    get.side_effect = [answer, *([b"[]"] if isinstance(answer, bytes) else [answer] * 2)]
    with pytest.raises(SystemExit, match=message):
        dependents("o/r", output_path=str(tmp_path), code_search=True, type=options.get("type", "repository"))
    read.assert_not_called()


@without_waiting
@with_api
@with_github_list
@with_index
@with_packages
def test_command_adds_search_to_repositories_only(request, sleep, tmp_path, monkeypatch):
    """With both types, the packages keep their two sources."""
    request.side_effect = _Api(_file("other/one"))
    options = ["--output_path", str(tmp_path), "--type", "all", "--code_search", "true"]
    monkeypatch.setattr("sys.argv", ["repostat", "dependents", "o/r", *options])
    cli_main()
    assert "other/one" in _saved(tmp_path)
    assert "other/one" not in _saved(tmp_path, "package")


@pytest.mark.parametrize(
    ("path", "fragment", "expected"),
    [
        pytest.param("requirements.txt", "My_Tool", True, id="other-spelling"),
        pytest.param("requirements.txt", "my-tool[all] ~= 1.0 ; python_version > '3'", True, id="extras-and-marker"),
        pytest.param("requirements.txt", "my-tool @ git+https://x.y/z", True, id="address"),
        pytest.param("requirements.txt", "x  # via my-tool", False, id="trailing-comment"),
        pytest.param("requirements.txt", "types-my-tool\nmy-tool-extra", False, id="longer-names"),
        pytest.param("environment.yml", "  - conda-forge::my-tool=1.2", True, id="conda-channel"),
        pytest.param("environment.yml", "  - my-tool 1.2.*", True, id="conda-version-after-space"),
        pytest.param("setup.cfg", "install_requires = my-tool>=1", True, id="setup-single-line"),
        pytest.param("setup.cfg", "[mypy-my-tool.*]", False, id="checker-section"),
        pytest.param("setup.py", "extras_require={'cli': ['my-tool']}", True, id="setup-list"),
        pytest.param("setup.py", "install_requires=[#'my-tool',", False, id="comment-after-bracket"),
        pytest.param("setup.py", "import my_tool\nname='my-tool'", False, id="setup-import-and-name"),
        pytest.param("pyproject.toml", 'my-tool = {version = "1"}', True, id="poetry-table"),
        pytest.param("pyproject.toml", 'my-tool = "^1.2"', True, id="poetry-version"),
        pytest.param("pyproject.toml", 'my-tool = [{version = "1"}]', True, id="poetry-several-versions"),
        pytest.param("pyproject.toml", '"my-tool (>=1.2,<2)",', True, id="version-in-parentheses"),
        pytest.param("pyproject.toml", 'name =  "my-tool"', False, id="project-name"),
        pytest.param("pyproject.toml", 'x = ["my-tool"]\n# "my_tool.*"', True, id="modules-in-comment"),
        pytest.param("pyproject.toml", 'my-tool = "pkg.cli:main"', False, id="script"),
        pytest.param("pyproject.toml", 'known-first-party = ["my_tool"]', False, id="sorter-setting"),
        pytest.param("pyproject.toml", '    "my_tool", "my_tool.*",', False, id="checker-modules"),
        pytest.param("pyproject.toml", '"my-tool" = "pkg.cli:main"', False, id="script-with-quoted-name"),
        pytest.param("pyproject.toml", '"my-tool" = "^1.2"', True, id="poetry-quoted-name"),
        pytest.param("pyproject.toml", 'x = ["my-tool>=1"]\ny = "my_tool.*"', True, id="requirement-and-modules"),
        pytest.param("setup.py", "extras_require={'my-tool': ['other']}", False, id="name-of-extra"),
        pytest.param("Pipfile", 'my-tool = "*"', True, id="pipfile"),
    ],
)
def test_requirement_is_told_from_other_mentions(path, fragment, expected):
    """Only a line that requires the package counts."""
    assert is_required("my-tool", path, f"numpy\n{fragment}\n") is expected
