import json
import shutil
from pathlib import Path
from unittest import mock

import pytest
from github.Issue import Issue

from repo_stats.github import GitHub

FIXTURE = Path(__file__).parent / "fixtures" / "dump-github_Borda-pyRepoStats.json"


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
