"""Regression tests for user summaries and comment timelines."""

import logging
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import pytest

from repo_stats.hosts import GitHub
from repo_stats.report import show_user_comments
from repo_stats.stats import compute_user_comment_timeline, compute_users_summary
from repo_stats.visual import draw_comments_timeline


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        pytest.param("issue", [0, 0, 0, 1, 0, 0, 1], id="issues-only"),
        pytest.param("PR", [1, 0, 0, 0, 0, 0, 1], id="prs-only"),
    ],
)
def test_summary_preserves_columns_for_single_type(kind, expected):
    """Keep the other ticket type's columns in place with zero counts."""
    summary = compute_users_summary([{"type": kind, "state": "open", "author": "me", "commenters": []}])
    assert list(summary) == [
        "opened PRs",
        "merged PRs",
        "commented PRs",
        "opened issues",
        "merged issues",
        "commented issues",
        "all opened",
    ]
    assert summary.loc["me"].tolist() == expected


def test_summary_includes_commenters_in_login_order_for_ties():
    """Commenters without tickets get credit and ties sort by login."""
    summary = compute_users_summary(
        [
            {"type": "issue", "state": "open", "author": "zoe", "commenters": ["tom", "amy"]},
            {"type": "PR", "state": "open", "author": "bob", "commenters": ["amy"]},
        ]
    )
    assert list(summary.index) == ["bob", "zoe", "amy", "tom"]
    assert summary.loc["amy"].tolist() == [0, 0, 1, 0, 0, 1, 0]


@pytest.fixture
def issue_comments(tmp_path):
    """Provide one issue comment below the default chart threshold."""
    host = GitHub("o/r", output_path=str(tmp_path), resolve_auth=False)
    host.data[host.DATA_KEY_COMMENTS] = [
        {"created_at": "2024-01-15", "parent_idx": 1, "parent_type": "issue", "author": "amy"}
    ]
    return host


def test_no_matching_comments_skips_report(issue_comments, tmp_path, caplog):
    """An unmatched parent type produces a warning and no files."""
    assert show_user_comments(issue_comments, parent_type="pr") is None
    assert not list(tmp_path.iterdir())
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_below_minimum_writes_only_csv(issue_comments, tmp_path, caplog):
    """Keep all contributions in the CSV without opening a figure."""
    before = plt.get_fignums()
    csv_path, figure_path = show_user_comments(issue_comments, freq="M")
    assert figure_path is None
    assert list(tmp_path.iterdir()) == [Path(csv_path)]
    assert pd.read_csv(csv_path, index_col=0).to_dict() == {"amy": {"2024-01": 1}}
    assert plt.get_fignums() == before
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_empty_chart_returns_figure_and_extras():
    """Direct chart calls always return a figure and extras."""
    fig, extras = draw_comments_timeline(pd.DataFrame())
    plt.close(fig)
    assert isinstance(fig, plt.Figure)
    assert extras == {}


def test_timeline_counts_every_comment_on_a_ticket(tmp_path):
    """Two comments by one user on one issue in one month are two contributions."""
    host = GitHub("o/r", output_path=str(tmp_path), resolve_auth=False)
    comments = [
        {"user": {"login": "amy"}, "body": "I can reproduce this on Linux.", "created_at": f"2024-01-{day}T00:00:00Z"}
        for day in (15, 16)
    ]
    issue = {"number": 1, "html_url": "https://github.com/o/r/issues/1", "comments": comments, "review_comments": []}

    timeline = compute_user_comment_timeline(host._convert_comments_timeline([issue]), freq="M")

    assert timeline.to_dict() == {"amy": {"2024-01": 2}}
