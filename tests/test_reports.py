"""Regression tests for user summaries and comment timelines."""

import logging
from pathlib import Path
from unittest import mock

import matplotlib.pyplot as plt
import pandas as pd
import pytest

from repo_stats.hosts import GitHub
from repo_stats.report import print_users_summary, show_user_comments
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


def test_exported_summary_sorts_ties_by_name(tmp_path):
    """Users with equal numbers in the sort column are in name order, whatever else they opened."""
    host = GitHub("o/r", output_path=str(tmp_path), resolve_auth=False)
    host.data[host.DATA_KEY_SIMPLE] = [
        {"type": "issue", "state": "open", "author": "zoe", "commenters": ["amy"]},
        {"type": "PR", "state": "open", "author": "bob", "commenters": []},
    ]
    csv_path = print_users_summary(host, ["opened issues"])
    assert list(pd.read_csv(csv_path, index_col="user").index) == ["zoe", "amy", "bob"]


def test_rerun_without_tickets_removes_outdated_summary(tmp_path, caplog):
    """A run without tickets deletes the summary of an earlier run, and no other file."""
    host = GitHub("o/r", output_path=str(tmp_path), resolve_auth=False)
    host.data[host.DATA_KEY_SIMPLE] = [{"type": "issue", "state": "open", "author": "amy", "commenters": []}]
    csv_path = print_users_summary(host, ["opened issues"])
    other = tmp_path / "github_o-other_users-summary.csv"
    other.touch()

    host.data[host.DATA_KEY_SIMPLE] = []
    assert print_users_summary(host, ["opened issues"]) is None

    assert list(tmp_path.iterdir()) == [other]
    assert csv_path in caplog.text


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


@pytest.mark.parametrize("fig_format", ["pdf", "csv"])
def test_below_minimum_writes_only_csv(issue_comments, tmp_path, caplog, fig_format):
    """Keep all contributions in the CSV without opening a figure."""
    before = plt.get_fignums()
    csv_path, figure_path = show_user_comments(issue_comments, freq="M", fig_format=fig_format)
    assert figure_path is None
    assert list(tmp_path.iterdir()) == [Path(csv_path)]
    assert pd.read_csv(csv_path, index_col=0).to_dict() == {"amy": {"2024-01": 1}}
    assert plt.get_fignums() == before
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.parametrize(
    ("comment_count", "outdated"),
    [pytest.param(0, {".csv", ".pdf"}, id="no-comments"), pytest.param(1, {".pdf"}, id="below-minimum")],
)
def test_rerun_removes_only_its_outdated_files(issue_comments, tmp_path, caplog, comment_count, outdated):
    """A run that skips a file deletes the one an earlier run saved under that name, and no other file."""
    issue_comments.min_contribution_count = 1
    saved = show_user_comments(issue_comments, freq="M", show_fig=False)
    (tmp_path / "github_o-r_user-comments_freq_M_type_all.png").touch()  # another figure format
    (tmp_path / "github_o-r_user-comments_freq_W_type_all.csv").touch()  # another frequency
    before = set(tmp_path.iterdir())

    issue_comments.min_contribution_count = 3
    issue_comments.data[issue_comments.DATA_KEY_COMMENTS] = issue_comments.data["comments_timeline"][:comment_count]
    show_user_comments(issue_comments, freq="M", show_fig=False)

    removed = before - set(tmp_path.iterdir())
    assert removed == {Path(path) for path in saved if Path(path).suffix in outdated}
    assert all(str(path) in caplog.text for path in removed)


@pytest.mark.parametrize("comment_count", [pytest.param(0, id="no-comments"), pytest.param(1, id="below-minimum")])
def test_rerun_keeps_file_in_format_never_saved(issue_comments, tmp_path, comment_count):
    """A format that no figure can be saved in names somebody else's file."""
    notes = tmp_path / "github_o-r_user-comments_freq_M_type_all.txt"
    notes.touch()
    issue_comments.data[issue_comments.DATA_KEY_COMMENTS] = issue_comments.data["comments_timeline"][:comment_count]
    show_user_comments(issue_comments, freq="M", show_fig=False, fig_format="txt")
    assert notes.exists()


@mock.patch("repo_stats.report.os.remove", autospec=True, side_effect=PermissionError("in use"))
def test_locked_outdated_figure_keeps_new_table(remove, issue_comments, caplog):
    """A figure that cannot be deleted does not cost the table of this run."""
    csv_path, figure_path = show_user_comments(issue_comments, freq="M", show_fig=False)
    assert Path(csv_path).exists()
    assert figure_path is None
    assert "Could not remove the outdated file" in caplog.text


def test_empty_chart_returns_figure_and_extras():
    """Direct chart calls always return a figure and extras."""
    fig, extras = draw_comments_timeline(pd.DataFrame())
    plt.close(fig)
    assert isinstance(fig, plt.Figure)
    assert extras == {}


@pytest.mark.parametrize(
    ("first", "second", "count"),
    [
        pytest.param({"id": 1}, {"id": 2}, 2, id="same-second"),
        pytest.param({"id": 1}, {"id": 1}, 1, id="copy"),
        # caches of earlier versions hold no IDs
        pytest.param({}, {"created_at": "2024-01-16T00:00:00Z"}, 2, id="no-id-other-day"),
        pytest.param({}, {"body": "It also fails on Windows."}, 2, id="no-id-same-second"),
        pytest.param({}, {}, 1, id="no-id-copy"),
    ],
)
def test_timeline_counts_each_comment_on_ticket_once(tmp_path, first, second, count):
    """Every comment of a user in one month counts, and a copy among the review comments adds nothing."""
    host = GitHub("o/r", output_path=str(tmp_path), resolve_auth=False)
    comment = {"user": {"login": "amy"}, "body": "It fails on Linux.", "created_at": "2024-01-15T00:00:00Z"}
    pull = {
        "number": 1,
        "html_url": "https://github.com/o/r/pull/1",
        "comments": [comment | first],
        "review_comments": [comment | second],
    }

    timeline = compute_user_comment_timeline(host._convert_comments_timeline([pull]), freq="M")

    assert timeline.to_dict() == {"amy": {"2024-01": count}}
