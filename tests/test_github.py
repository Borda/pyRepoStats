"""Check GitHub ticket collection and reporting."""

import json
import shutil
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest
from github import GithubException, RateLimitExceededException
from github.Issue import Issue
from requests.exceptions import ReadTimeout

from repo_stats.github import GitHub
from repo_stats.stats import compute_user_comment_timeline

FIXTURE = Path(__file__).parent / "fixtures" / "dump-github_Borda-pyRepoStats.json"


def _scraper(tmp_path, count=3):
    """Provide a repeatable issue listing and serializable repository info at the PyGithub boundary."""
    host = GitHub("o/r", str(tmp_path), auth_token="dummy-token")
    host.repo = mock.MagicMock(
        full_name="o/r", description="", stargazers_count=0, forks_count=0, open_issues_count=count
    )
    host.repo.name = "r"
    listing = host.repo.get_issues.return_value
    listing.totalCount = count
    listing.__iter__.return_value = [
        mock.Mock(
            number=i,
            html_url=f"https://github.com/o/r/issues/{i}",
            url=f"issues/{i}",
            state="open",
            title="issue",
            user=None,
            created_at=datetime(2024, 1, 1),
            updated_at=datetime(2024, 1, 2),
            closed_at=None,
            comments=0,
            comments_url=f"issues/{i}/comments",
        )
        for i in range(1, count + 1)
    ]
    return host


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        pytest.param(ReadTimeout("dummy-token"), "ReadTimeout", id="timeout"),
        pytest.param(GithubException(404, {"message": "dummy-token"}), "404", id="missing"),
        pytest.param(GithubException(403, {"message": "dummy-token"}), "403", id="forbidden"),
    ],
)
def test_scrape_retries_only_failed_issue(tmp_path, caplog, error, reason):
    """Save completed neighbors and retry just the failed issue without leaking exception text."""
    host = _scraper(tmp_path)
    host.repo.get_issue.side_effect = [mock.MagicMock(), error, mock.MagicMock()]
    host.fetch_data()

    tickets = json.loads((tmp_path / "dump-github_o-r.json").read_text(encoding="utf-8"))["raw_tickets"]
    assert tickets["1"]["comments"] == tickets["3"]["comments"] == []
    assert tickets["2"]["updated_at"] is None
    assert host.outdated == 1
    assert any("2" in message and reason in message for message in caplog.messages)
    assert "dummy-token" not in caplog.text
    assert host.API_LIMIT_MESSAGE not in caplog.text

    retry = _scraper(tmp_path)
    retry.fetch_data()
    retry.repo.get_issue.assert_called_once_with(2)
    assert retry.outdated == 0


@pytest.mark.parametrize("error", [RateLimitExceededException(403, {}), GithubException(429, {})])
def test_limit_stops_only_current_scrape(tmp_path, caplog, error):
    """Keep earlier work on a limit and allow the next instance to resume."""
    host = _scraper(tmp_path)
    host.repo.get_issue.side_effect = [mock.MagicMock(), error]
    host.fetch_data()

    assert host.repo.get_issue.call_args_list == [mock.call(1), mock.call(2)]
    assert host.API_LIMIT_MESSAGE in caplog.text
    assert host.outdated == 2
    tickets = json.loads((tmp_path / "dump-github_o-r.json").read_text(encoding="utf-8"))["raw_tickets"]
    assert tickets["1"]["comments"] == []
    assert tickets["2"]["updated_at"] is tickets["3"]["updated_at"] is None

    retry = _scraper(tmp_path)
    retry.fetch_data()
    assert retry.repo.get_issue.call_args_list == [mock.call(2), mock.call(3)]
    assert retry.outdated == 0


@pytest.mark.parametrize("stage", ["details", "reviews"])
def test_pull_timeout_leaves_overview_for_retry(tmp_path, stage):
    """Keep the original PR overview when fetching details or review comments times out."""
    host = _scraper(tmp_path)
    pull = mock.Mock(merged=True, merged_at=None, url="pull/1", html_url="https://github.com/o/r/pull/1")
    pull.get_review_comments.side_effect = ReadTimeout
    host.repo.get_pull.side_effect = [ReadTimeout] if stage == "details" else [pull, pull]
    overview = {"number": 1, "html_url": pull.html_url, "state": "closed", "updated_at": "2024-01-02"}

    tickets = host._update_details({}, {"1": overview.copy()})

    assert tickets["1"] == {**overview, "updated_at": None, "fetch_failed": True}
    host.repo.get_issue.assert_not_called()


def test_failed_issues_do_not_block_the_others(tmp_path):
    """Items that failed in one run come after the ones that run never reached."""
    host = _scraper(tmp_path, count=5)
    host.repo.get_issue.side_effect = ReadTimeout
    host.fetch_data()

    retry = _scraper(tmp_path, count=5)
    retry.fetch_data()
    assert retry.repo.get_issue.call_args_list == [mock.call(i) for i in (4, 5, 1, 2, 3)]


def test_recovered_issue_is_fetched_despite_failing_ones(tmp_path):
    """An issue that works again gets its turn although four others, listed before it, always time out.

    The cache comes from a version that only marked a failure, so all five start out equal.
    """
    tickets = {
        str(i): {
            "number": i,
            "html_url": f"https://github.com/o/r/issues/{i}",
            "updated_at": None,
            "comments": 0,
            "fetch_failed": True,
        }
        for i in range(1, 6)
    }
    cache = tmp_path / "dump-github_o-r.json"
    cache.write_text(json.dumps({"version": "0.2.0", "raw_tickets": tickets}), encoding="utf-8")

    def _get_issue(number):
        if number < 5:
            raise ReadTimeout
        return mock.MagicMock()

    for _ in range(2):
        host = _scraper(tmp_path, count=5)
        host.repo.get_issue.side_effect = _get_issue
        host.fetch_data()

    saved = json.loads(cache.read_text(encoding="utf-8"))["raw_tickets"]
    assert [number for number, ticket in saved.items() if ticket["updated_at"]] == ["5"]


@pytest.mark.parametrize(
    ("comment_ids", "review_ids"),
    [pytest.param([1, 2], [], id="comments"), pytest.param([], [1, 2], id="review-comments")],
)
def test_fetched_comments_of_same_second_count_separately(tmp_path, comment_ids, review_ids):
    """Two equal comments by one user in one second stay two contributions, because GitHub gives each its own ID."""
    host = _scraper(tmp_path)
    posted = datetime(2024, 1, 15)
    comments, reviews = (
        [
            mock.Mock(id=i, user=mock.Mock(login="amy"), body="Fails on Linux.", created_at=posted, updated_at=posted)
            for i in ids
        ]
        for ids in (comment_ids, review_ids)
    )
    host.repo.get_issue.return_value.get_comments.return_value = comments
    host.repo.get_pull.return_value.get_review_comments.return_value = reviews
    overview = {"number": 1, "html_url": "https://github.com/o/r/pull/1", "updated_at": "2024-01-15"}

    tickets = host._update_details({}, {"1": overview})

    timeline = compute_user_comment_timeline(host._convert_comments_timeline(tickets.values()), freq="M")
    assert timeline.to_dict() == {"amy": {"2024-01": 2}}


def test_transport_streak_resets_after_success(tmp_path, caplog):
    """Stop after three consecutive failed items, excluding failures before a success."""
    host = _scraper(tmp_path, count=6)
    host.repo.get_issue.side_effect = [ReadTimeout, mock.MagicMock(), ReadTimeout, ReadTimeout, ReadTimeout]
    host.fetch_data()

    assert host.repo.get_issue.call_args_list == [mock.call(i) for i in range(1, 6)]
    assert host.outdated == 5
    assert host.data["raw_tickets"]["6"]["updated_at"] is None
    assert host.API_LIMIT_MESSAGE not in caplog.text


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
