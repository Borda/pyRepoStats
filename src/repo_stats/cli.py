"""
Copyright (C) 2020-2021 Jiri Borovec <...>
"""

import logging
import os
from typing import Literal

import matplotlib.pyplot as plt
import pandas as pd
from jsonargparse.typing import NonNegativeInt, PositiveInt, SecretStr

from repo_stats.hosts import GitHub
from repo_stats.hosts.dependents import IncompleteDependentsError
from repo_stats.metrics.common import MetricsError
from repo_stats.report import print_users_summary, save_partial_dependents, show_dependents, show_user_comments
from repo_stats.stats import DATETIME_FREQ

PATH_ROOT = os.path.dirname(os.path.dirname(__file__))
#: take global setting from OS env
SHOW_FIGURES = bool(int(os.getenv("SHOW_FIGURE", default=1)))


def _unwrap_token(token: SecretStr | str | None) -> str | None:
    """Reveal CLI secrets only when passing credentials to GitHub."""
    return token.get_secret_value() if isinstance(token, SecretStr) else token


def scrape(
    github_repo: str,
    auth_token: SecretStr | str | None = None,
    output_path: str = PATH_ROOT,
):
    """Scrape repository data from GitHub.

    Args:
        github_repo: GitHub repository in format <owner>/<name>.
        auth_token: Personal Auth token needed for higher API request limit.
        output_path: Path to output directory.

    """
    host = GitHub(
        repo_name=github_repo,
        output_path=output_path,
        auth_token=_unwrap_token(auth_token),
        min_contribution=1,  # Default value, not relevant for scraping
    )

    host.fetch_data(offline=False)
    if host.outdated > 0:
        exit("The update failed to complete, please try again.")

    logging.info("Data scraped successfully.")


def analyze(
    github_repo: str,
    auth_token: SecretStr | str | None = None,
    output_path: str = PATH_ROOT,
    min_contribution: int = 3,
    offline: bool = True,
    users_summary: list[str] | None = None,
    user_comments: list[Literal["D", "W", "M", "Y", "issue", "pr", "all"]] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    figure_format: str = "pdf",
):
    """Analyze repository data.

    Args:
        github_repo: GitHub repository in format <owner>/<name>.
        auth_token: Personal Auth token needed for higher API request limit.
        output_path: Path to output directory.
        min_contribution: Specify minimal user contribution for visualisations.
        offline: Skip updating data from web (default: True, uses cached data).
        users_summary: Show the summary stats for each user, the first one is used for sorting.
        user_comments: Select combination of granularity of timeline - [D]ay, [W]eek, [M]onth and [Y]ear,
            and item type - issue or PR. Valid values: D, W, M, Y, issue, pr, all.
        date_from: Define beginning time period.
        date_to: Define ending time period.
        figure_format: File format of saved figures - pdf, png, svg, ...

    """
    # default display size was changed in pandas v0.23; set here so that importing the package leaves the caller's
    # pandas options alone
    pd.set_option("display.max_columns", 20)
    host = GitHub(
        repo_name=github_repo,
        output_path=output_path,
        auth_token=_unwrap_token(auth_token),
        min_contribution=min_contribution,
        resolve_auth=not offline,
    )

    # Load data (offline by default, can fetch fresh data if offline=False)
    host.fetch_data(offline=offline)
    if offline and host.DATA_KEY_RAW_TICKETS not in host.data:
        raise SystemExit(
            f"No cache. Run 'repostat scrape {github_repo}' with the same --output_path or retry with --offline false."
        )
    if not offline and host.outdated > 0:
        exit("The update failed to complete, please try it again or run offline.")

    host.set_time_period(date_from=date_from, date_to=date_to)
    host.preprocess_data()

    logging.info("Process requested stats...")
    if users_summary:
        print_users_summary(host, columns=users_summary)

    if user_comments:
        freqs = [f for f in user_comments if f in DATETIME_FREQ]
        types = [t for t in user_comments if t not in DATETIME_FREQ]
        if not freqs:
            logging.warning(
                f"You have requested {user_comments} but none of them is time aggregation: {DATETIME_FREQ.keys()}"
            )
        # if none set, use all
        types = types or ["all"]
        for freq in freqs:
            for tp in types:
                tp = "" if tp.lower() == "all" else tp
                show_user_comments(host, freq=freq, parent_type=tp, show_fig=SHOW_FIGURES, fig_format=figure_format)

    # at the end show all figures
    if SHOW_FIGURES:
        plt.show()


def dependents(
    github_repo: str,
    output_path: str = PATH_ROOT,
    type: Literal["repository", "package", "all"] = "repository",
    min_stars: NonNegativeInt = 0,
    max_pages: PositiveInt | None = None,
) -> None:
    """List what depends on a repository, with stars and forks, from its public GitHub page.

    Args:
        github_repo: GitHub repository in format <owner>/<name>.
        output_path: Path to output directory.
        type: Type of dependents to list.
        min_stars: Hide dependents with fewer stars in the printed table.
        max_pages: Number of pages to read at most for each type, with 30 entries on each; all by default.

    """
    host = GitHub(repo_name=github_repo, output_path=output_path, resolve_auth=False)
    for name in ["repository", "package"] if type == "all" else [type]:
        try:
            listed = host.fetch_dependents(name, max_pages=max_pages)
        except IncompleteDependentsError as error:
            path = save_partial_dependents(host, name, error.found)
            raise SystemExit(
                f"Reading the {name} dependents ended early, the {len(error.found)} read so far are in {path}: {error}"
            ) from error
        except MetricsError as error:
            raise SystemExit(f"Reading the {name} dependents failed, no table of them was saved: {error}") from error
        show_dependents(host, name, listed.dependents, min_stars=min_stars)
        if not listed.is_complete:
            logging.warning("GitHub lists more %s dependents, raise --max_pages to read them.", name)
        elif listed.total and listed.total > len(listed.dependents):
            logging.warning(
                "GitHub counts %s %s dependents, but its pages list %s entries from %s repositories.",
                f"{listed.total:,}",
                name,
                f"{listed.entry_count:,}",
                f"{len(listed.dependents):,}",
            )
