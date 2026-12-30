"""Tables and charts from the data of a host: the user summary, the comment timeline and the dependents."""

import logging
import os

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.backend_bases import FigureCanvasBase
from tabulate import tabulate

from repo_stats.hosts import Host
from repo_stats.hosts.dependents import Dependent
from repo_stats.stats import compute_user_comment_timeline, compute_users_summary
from repo_stats.visual import draw_comments_timeline

#: template name for exporting CSV with users overview
CSV_USERS_SUMMARY = "%s_%s_users-summary.csv"
#: template name for exporting CSV with comment's contributions
CSV_USER_COMMENTS = "%s_%s_user-comments_freq_%s_type_%s.csv"
#: template name for exporting Figure/PDF with comment's contributions
PDF_USER_COMMENTS = "%s_%s_user-comments_freq_%s_type_%s.pdf"
#: template name for exporting CSV with dependents
CSV_DEPENDENTS = "%s_%s_dependents_%s.csv"


def print_users_summary(host: Host, columns: list[str]) -> str | None:
    """Show user contribution overview and print table to terminal with selected `columns`.

    Without tickets no table is written, and one that an earlier run saved is deleted.

    Args:
        host: host with loaded and preprocessed data
        columns: select columns to be shown in terminal

    Returns:
        path to the exported table, or None without tickets
    """
    logging.debug("Show users summary...")
    assert host.DATA_KEY_SIMPLE in host.data, "forgotten call `_convert_to_simple`"

    csv_path = os.path.join(host.output_path, CSV_USERS_SUMMARY % (host.HOST_NAME, host.name))
    if not host.data.get(host.DATA_KEY_SIMPLE):
        logging.warning("No data to process/show.")
        _remove_outdated(csv_path)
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
    df_users = df_users.sort_index().sort_values(columns[0], ascending=False, kind="stable")  # ties by name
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


def _remove_outdated(*paths: str) -> None:
    """Delete files of an earlier run that this run would replace but has no data for."""
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            continue
        except OSError as error:  # e.g. open in a viewer; the new table still has to be saved
            logging.warning("Could not remove the outdated file: %s (%s)", path, error)
            continue
        logging.warning("Removed the outdated file: %s", path)


def show_user_comments(
    host: Host, freq: str = "W", parent_type: str = "", show_fig: bool = True, fig_format: str = "pdf"
) -> tuple[str, str | None] | None:
    """Export all matching comments and chart users meeting the contribution minimum.

    A file that is not written, for lack of data, is deleted if an earlier run saved it under the same name.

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
    name_parts = (host.HOST_NAME, host.name, freq, parent_type or "all")
    csv_path = os.path.join(host.output_path, CSV_USER_COMMENTS % name_parts)
    fig_name = os.path.splitext(PDF_USER_COMMENTS % name_parts)[0]
    fig_suffix = fig_format.lstrip(".").lower()
    fig_path = os.path.join(host.output_path, f"{fig_name}.{fig_suffix}")
    # no figure can exist in a format that cannot be saved, so a file with such a suffix is not ours to delete
    old_figures = [fig_path] if fig_suffix in FigureCanvasBase.get_supported_filetypes() else []
    if df_comments.empty:
        logging.warning("No comments match the requested timeline.")
        _remove_outdated(csv_path, *old_figures)
        return None

    df_comments.to_csv(csv_path)
    cum_sum = df_comments.sum(axis=0)
    select_users = list(cum_sum[cum_sum >= host.min_contribution_count].index)
    if not select_users:
        logging.warning("No users meet the minimum contribution count of %s.", host.min_contribution_count)
        _remove_outdated(*old_figures)
        return csv_path, None

    fig, extras = draw_comments_timeline(
        df_comments[select_users],
        title=f"User comments aggregation @{host.timestamp} - Freq: {freq}, Type:{parent_type or 'all'}",
    )
    fig.savefig(fig_path, bbox_extra_artists=(extras["legend"], extras["colorbar"]), bbox_inches="tight")
    if not show_fig:
        plt.close(fig)

    return csv_path, fig_path


def _save_dependents(csv_path: str, dependents: list[Dependent]) -> pd.DataFrame:
    """Write the table of dependents, the most starred first."""
    df_dependents = pd.DataFrame(dependents).set_index("repository")
    df_dependents = df_dependents.sort_index().sort_values("stars", ascending=False, kind="stable")  # ties by name
    df_dependents.to_csv(csv_path)
    return df_dependents


def save_partial_dependents(host: Host, dependent_type: str, dependents: list[Dependent]) -> str:
    """Export what a stopped run has read, under its own name, so that the table of a complete run stays.

    Args:
        host: host of the repository they depend on
        dependent_type: `repository` or `package`
        dependents: repositories read so far

    Returns:
        path to the exported table
    """
    csv_name = CSV_DEPENDENTS % (host.HOST_NAME, host.name, f"{dependent_type}_partial")
    csv_path = os.path.join(host.output_path, csv_name)
    _save_dependents(csv_path, dependents)
    return csv_path


def show_dependents(host: Host, dependent_type: str, dependents: list[Dependent], min_stars: int = 0) -> str | None:
    """Export the dependents of one type, the most starred first, and print those with enough stars.

    Without dependents no table is written, and one that an earlier run saved is deleted.

    Args:
        host: host of the repository they depend on
        dependent_type: `repository` or `package`
        dependents: repositories to show
        min_stars: hide dependents with fewer stars in the terminal

    Returns:
        path to the exported table, or None without dependents
    """
    csv_path = os.path.join(host.output_path, CSV_DEPENDENTS % (host.HOST_NAME, host.name, dependent_type))
    if not dependents:
        logging.warning("No %s dependents of %s.", dependent_type, host.repo_name)
        _remove_outdated(csv_path)
        return None

    df_dependents = _save_dependents(csv_path, dependents)
    logging.info("Saved %s %s dependents to: %s", len(df_dependents), dependent_type, csv_path)
    df_shown = df_dependents[df_dependents["stars"] >= min_stars]
    print(
        f"\n{dependent_type.capitalize()} dependents of {host.repo_name}:"
        f" {len(df_shown)} of {len(df_dependents)} with at least {min_stars} stars\n"
    )
    if not df_shown.empty:
        df_shown.index = df_shown.index.map(lambda name: host.USER_URL_TEMPLATE % {"user": name})
        print(tabulate(df_shown, tablefmt="pipe", headers="keys"))
    return csv_path
