"""Check GitHub ticket collection and reporting."""

import json
import shutil
from pathlib import Path
from unittest import mock

import pytest
from github.Issue import Issue

from repo_stats.github import GitHub

FIXTURE = Path(__file__).parent / "fixtures" / "dump-github_Borda-pyRepoStats.json"


@pytest.fixture
def issue():
    """Provide one issue with a comment edited after publication."""
    return {
        "number": 7,
        "html_url": "https://github.com/example/project/issues/7",
        "state": "open",
        "user": {"login": "reporter"},
        "created_at": "2023-12-01T00:00:00Z",
        "comments": [
            {
                "user": {"login": "alice"},
                "body": "I can reproduce this on Linux.",
                "created_at": "2024-01-15T00:00:00Z",
                "updated_at": "2024-02-15T00:00:00Z",
            }
        ],
        "review_comments": [],
    }


@pytest.mark.parametrize(
    ("start", "end", "authors"),
    [
        pytest.param("2024-01-01", "2024-01-31", ["alice"], id="creation-month"),
        pytest.param("2024-02-01", "2024-02-29", [], id="edit-month"),
    ],
)
def test_reports_count_edited_comment_in_creation_month(tmp_path, issue, start, end, authors):
    """Keep summary and timeline contributions in the month the comment was posted."""
    host = GitHub("example/project", output_path=str(tmp_path), resolve_auth=False)
    host.set_time_period(start, end)

    (ticket,) = host._convert_to_simple([issue])
    timeline = host._convert_comments_timeline([issue])

    assert (ticket["commenters"], [entry["author"] for entry in timeline]) == (authors, authors)


@pytest.mark.parametrize("repo", ["example/pull-tools", "example/pull"])
def test_reports_classify_ticket_by_url_suffix(tmp_path, issue, repo):
    """Keep ticket and comment types independent of the repository name."""
    host = GitHub(repo, output_path=str(tmp_path), resolve_auth=False)
    issue["html_url"] = f"https://github.com/{repo}/issues/7"
    pr = {**issue, "number": 8, "html_url": f"https://github.com/{repo}/pull/8"}

    tickets = host._convert_to_simple([issue, pr])
    comments = host._convert_comments_timeline([issue, pr])

    assert [ticket["type"] for ticket in tickets] == ["issue", "PR"]
    assert [comment["parent_type"] for comment in comments] == ["issue", "PR"]


def test_issue_details_skip_pull_requests(tmp_path):
    """Fetch only issue comments when the repository name contains pull."""
    repo = "example/pull"
    host = GitHub(repo, output_path=str(tmp_path), resolve_auth=False)
    host.repo = mock.MagicMock()
    item = {"number": 7, "html_url": f"https://github.com/{repo}/issues/7"}

    host._update_detail((7, item))

    host.repo.get_issue.assert_called_once_with(7)
    host.repo.get_pull.assert_not_called()


@pytest.mark.parametrize(("kind", "extra"), [("issues", {}), ("pull", {"pull_request": {"url": "u", "html_url": "h"}})])
def test_overview_needs_no_request_per_item(kind, extra, tmp_path):
    """The listing holds all overview fields, so reading an item must not make PyGithub fetch it again."""
    url = "https://api.github.com/repos/o/r/issues/1"
    attributes = {
        "number": 1,
        "url": url,
        "html_url": f"https://github.com/o/r/{kind}/1",
        "state": "open",
        "title": "t",
        "user": {"login": "me"},
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-01-01T00:00:00Z",
        "closed_at": None,
        "comments": 0,
        "comments_url": f"{url}/comments",
        **extra,
    }
    requester = mock.Mock(is_not_lazy=True)
    requester.requestJsonAndCheck.return_value = ({}, attributes)
    listing = mock.MagicMock(totalCount=1)
    listing.__iter__.return_value = [Issue(requester, {}, attributes)]
    host = GitHub("o/r", output_path=str(tmp_path), auth_token="t")
    host.repo = mock.Mock()
    host.repo.get_issues.return_value = listing

    (item,) = host._fetch_overview()

    requester.requestJsonAndCheck.assert_not_called()
    assert ("pull_request" in item) == (kind == "pull")


def test_refresh_keeps_unchanged_tickets(tmp_path):
    """Repeated updates without news on GitHub leave the cached tickets as they are."""
    cache = Path(shutil.copy(FIXTURE, tmp_path))
    tickets = json.loads(FIXTURE.read_text(encoding="utf-8"))["raw_tickets"]
    for _ in range(2):
        host = GitHub("Borda/pyRepoStats", output_path=str(tmp_path), auth_token="t")
        with (
            mock.patch.object(host, "_fetch_info", return_value=[]),
            mock.patch.object(host, "_fetch_overview", return_value=list(tickets.values())),
        ):
            host.fetch_data()
    assert json.loads(cache.read_text(encoding="utf-8"))["raw_tickets"] == tickets
