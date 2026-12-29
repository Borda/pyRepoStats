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
from repo_stats.metrics.common import MetricsError
from repo_stats.report import print_users_summary, show_dependents, show_user_comments
from repo_stats.stats import DATETIME_FREQ

PATH_ROOT = os.path.dirname(os.path.dirname(__file__))
#: take global setting from OS env
SHOW_FIGURES = bool(int(os.getenv("SHOW_FIGURE", default=1)))
#: what depends on a repository: other repositories, packages, or both
DependentType = Literal["repository", "package", "all"]


def _dependent_types(selected: DependentType) -> list[str]:
    """Resolve `all` to the types GitHub knows."""
    return ["repository", "package"] if selected == "all" else [selected]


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
    dependents: DependentType | None = None,
    min_stars: NonNegativeInt = 0,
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
        dependents: Show what depends on the repository, as fetched before with `fetch_repo_dependents`.
        min_stars: Hide dependents with fewer stars in the printed table.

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
    # dependents are fetched on their own, so a report of them alone works without a scrape
    needs_tickets = bool(users_summary or user_comments) or not dependents
    if offline and needs_tickets and host.DATA_KEY_RAW_TICKETS not in host.data:
        raise SystemExit(
            f"No cache. Run 'repostat scrape {github_repo}' with the same --output_path or retry with --offline false."
        )
    if not offline and host.outdated > 0:
        exit("The update failed to complete, please try it again or run offline.")

    dependent_types = _dependent_types(dependents) if dependents else []
    if any(name not in host.data.get(host.DATA_KEY_DEPENDENTS, {}) for name in dependent_types):
        raise SystemExit(
            f"No dependents in the cache. Run 'repostat fetch_repo_dependents {github_repo} --dependent_type"
            f" {dependents}' with the same --output_path."
        )

    if needs_tickets:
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

    for dependent_type in dependent_types:
        show_dependents(host, dependent_type, min_stars=min_stars)

    # at the end show all figures
    if SHOW_FIGURES:
        plt.show()


def fetch_repo_dependents(
    github_repo: str,
    output_path: str = PATH_ROOT,
    dependent_type: DependentType = "repository",
    max_pages: PositiveInt = 30,
):
    """Fetch what depends on a repository, with stars and forks, from its public GitHub page.

    Args:
        github_repo: GitHub repository in format <owner>/<name>.
        output_path: Path to output directory.
        dependent_type: Type of dependents to fetch.
        max_pages: Number of pages to read at most for each type, with 30 entries on each.

    """
    host = GitHub(repo_name=github_repo, output_path=output_path, resolve_auth=False)
    for name in _dependent_types(dependent_type):
        try:
            host.fetch_dependents(name, max_pages=max_pages)
        except MetricsError as error:
            raise SystemExit(f"Fetching the {name} dependents failed, the cache keeps what it had: {error}") from error
        stored = host.data[host.DATA_KEY_DEPENDENTS][name]
        logging.info("Saved %s %s dependents.", len(stored["items"]), name)
        if not stored["is_complete"]:
            logging.warning("GitHub lists more %s dependents, raise --max_pages to read them.", name)
