"""Tables and charts from the data of a host: the user summary and the comment timeline."""

import logging
import os

import matplotlib.pyplot as plt
from tabulate import tabulate

from repo_stats.hosts import Host
from repo_stats.stats import compute_user_comment_timeline, compute_users_summary
from repo_stats.visual import draw_comments_timeline

#: template name for exporting CSV with users overview
CSV_USERS_SUMMARY = "%s_%s_users-summary.csv"
#: template name for exporting CSV with comment's contributions
CSV_USER_COMMENTS = "%s_%s_user-comments_freq_%s_type_%s.csv"
#: template name for exporting Figure/PDF with comment's contributions
PDF_USER_COMMENTS = "%s_%s_user-comments_freq_%s_type_%s.pdf"


def print_users_summary(host: Host, columns: list[str]) -> str | None:
    """Show user contribution overview and print table to terminal with selected `columns`.

    Args:
        host: host with loaded and preprocessed data
        columns: select columns to be shown in terminal

    Returns:
        path to the exported table
    """
    logging.debug("Show users summary...")
    assert host.DATA_KEY_SIMPLE in host.data, "forgotten call `_convert_to_simple`"

    if not host.data.get(host.DATA_KEY_SIMPLE):
        logging.warning("No data to process/show.")
        return None

    df_users = compute_users_summary(
        host.data[host.DATA_KEY_SIMPLE],
        datetime_from=host.datetime_from,
        datetime_to=host.datetime_to,
    )

    # filter columns which are possible
    avail_columns = df_users.columns
    miss_columns = [c for c in columns if c not in avail_columns]
    if miss_columns:
        logging.warning(
            f"You save requested following columns {miss_columns} which are missing in the table,"
            f" these columns are available: {avail_columns}"
        )
    columns = [c for c in columns if c in avail_columns]

    if not columns:
        columns = list(df_users.columns)
        logging.warning(f"You have not set any column was recognised, so we show all: {columns}")

    # filter just some columns
    df_users = df_users[columns]
    df_users = df_users.sort_values(columns[0], ascending=False, kind="stable")
    csv_path = os.path.join(host.output_path, CSV_USERS_SUMMARY % (host.HOST_NAME, host.name))
    df_users.to_csv(csv_path)
    df_users.index = df_users.index.map(lambda u: host.USER_URL_TEMPLATE % {"user": u})
    print(
        tabulate(
            df_users[df_users[columns[0]] >= host.min_contribution_count],
            tablefmt="pipe",
            headers="keys",
        )
    )
    return csv_path


def show_user_comments(
    host: Host, freq: str = "W", parent_type: str = "", show_fig: bool = True, fig_format: str = "pdf"
) -> tuple[str, str | None] | None:
    """Export all matching comments and chart users meeting the contribution minimum.

    Args:
        host: host with loaded and preprocessed data
        freq: aggregation frequency - Day, Week, Month, ...
        parent_type: item kind like issue/PR
        show_fig: show figure after all
        fig_format: file format of the saved figure, any matplotlib supports - pdf, png, svg, ...

    Returns:
        None if no comments match. Otherwise, the CSV path and the figure path,
        with None for the figure path if no user meets the minimum.
    """
    logging.info(f'Show comments aggregation for freq: "{freq}" & type: "{parent_type}"')
    assert host.DATA_KEY_COMMENTS in host.data, "forgotten call `convert_comments_timeline`"

    df_comments = compute_user_comment_timeline(
        host.data[host.DATA_KEY_COMMENTS],
        parent_type=parent_type,
        freq=freq,
    )
    if df_comments.empty:
        logging.warning("No comments match the requested timeline.")
        return None

    csv_path = os.path.join(
        host.output_path, CSV_USER_COMMENTS % (host.HOST_NAME, host.name, freq, parent_type or "all")
    )
    df_comments.to_csv(csv_path)

    cum_sum = df_comments.sum(axis=0)
    select_users = list(cum_sum[cum_sum >= host.min_contribution_count].index)
    if not select_users:
        logging.warning("No users meet the minimum contribution count of %s.", host.min_contribution_count)
        return csv_path, None

    fig, extras = draw_comments_timeline(
        df_comments[select_users],
        title=f"User comments aggregation @{host.timestamp} - Freq: {freq}, Type:{parent_type or 'all'}",
    )
    fig_name = PDF_USER_COMMENTS % (host.HOST_NAME, host.name, freq, parent_type or "all")
    fig_path = os.path.join(host.output_path, f"{os.path.splitext(fig_name)[0]}.{fig_format.lstrip('.').lower()}")
    fig.savefig(fig_path, bbox_extra_artists=(extras["legend"], extras["colorbar"]), bbox_inches="tight")
    if not show_fig:
        plt.close(fig)

    return csv_path, fig_path
