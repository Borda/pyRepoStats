"""
Copyright (C) 2020-2021 Jiri Borovec <...>
"""

import logging
import os
import re
from abc import abstractmethod
from dataclasses import asdict
from datetime import UTC, datetime

from repo_stats.data_io import convert_date, is_in_time_period, load_data, save_data
from repo_stats.hosts.dependents import Dependent


class Host:
    """Template for any Git host."""

    #: host name, server
    HOST_NAME = "unknown"
    #: if host provides direct link to user
    USER_URL_TEMPLATE = "%(user)s"
    #: limit number of parallel requests to host
    NB_PARALLEL_REQUESTS = 7
    #: kay to the raw fetch data from host
    DATA_KEY_RAW_INFO = "raw_info"
    #: key to the raw fetch data from host
    DATA_KEY_RAW_TICKETS = "raw_tickets"
    #: simplified host data, collection of issues/PRs
    DATA_KEY_SIMPLE = "simple_tickets"
    #: timeline of all comments in the repo
    DATA_KEY_COMMENTS = "comments_timeline"
    #: repositories that depend on this one, per type of dependents
    DATA_KEY_DEPENDENTS = "dependents"
    #: define bot users as name pattern
    USER_BOTS = []
    #: OS env. variable for getting Token
    OS_ENV_AUTH_TOKEN = "AUTH_API_TOKEN"
    #: common spam messages, no special value to give credit for it...
    SPAM_MESSAGES = (
        "done",
        "LGTM",
        "looks good to me",
        r"(Awesome|great|good|nice|well)\s+(work|job|done|neat)",
        "Thank you",
        "Thanks",
    )

    def __init__(
        self,
        repo_name: str,
        output_path: str,
        auth_token: str | None = None,
        min_contribution: int = 3,
        resolve_auth: bool = True,
    ):
        """
        Args:
            repo_name: Repository name, need to new unique
            output_path: Path to saving dumped cache, csw tables, pdf figures
            auth_token: authentication token for API access
            min_contribution: minimal nb contributions for visualization
            resolve_auth: resolve missing credentials from the environment or host CLI
        """
        self.repo_name = repo_name
        self.name = repo_name.replace("/", "-")
        self.output_path = os.path.realpath(os.path.expanduser(output_path))
        assert os.path.isdir(self.output_path), f"Wrong folder: {self.output_path}"
        self.min_contribution_count = min_contribution
        self.auth_token = auth_token or (self._resolve_token() if resolve_auth else None)

        self.data = {}
        self.outdated = 0
        self.timestamp = None
        self.datetime_from = None
        self.datetime_to = None

    #: extra OS env. variables tried after `OS_ENV_AUTH_TOKEN`
    OS_ENV_AUTH_TOKEN_FALLBACKS: tuple = ()

    def _token_from_cli(self) -> str | None:
        """Last-resort token source, e.g. a logged-in host CLI; no source by default."""
        return None

    def _resolve_token(self) -> str | None:
        """Find a token without ever logging its value: OS env. variables first, then the host CLI."""
        for env_name in (self.OS_ENV_AUTH_TOKEN, *self.OS_ENV_AUTH_TOKEN_FALLBACKS):
            if os.getenv(env_name):
                logging.debug(f"Using `{env_name}` from your OS environment variables...")
                return os.getenv(env_name)
        token = self._token_from_cli()
        if token:
            logging.debug("Using the token of the logged-in host CLI...")
        return token

    @staticmethod
    def _is_spam_message(msg: str, thr: float = 0.2) -> bool:
        """Filter useless / spam messages, if the spa text takes most of the comment.

        >>> Host._is_spam_message("lgtm !")
        True
        >>> Host._is_spam_message("just fine...")
        False
        >>> Host._is_spam_message("Well   Done.")
        True
        """
        ratio = 0
        msg = " ".join(msg.split()).lower()
        for spam in Host.SPAM_MESSAGES:
            found = re.search(spam.lower(), msg)
            if found:
                ratio += len(found.group())
        if ratio:
            ratio /= float(len(msg))
        return ratio >= thr

    @abstractmethod
    def _convert_to_simple(self, collection: list[dict]) -> list[dict]:
        """Aggregate issue/PR affiliations."""

    @abstractmethod
    def _convert_comments_timeline(self, issues: list[dict]) -> list[dict]:
        """Aggregate comments for all issue/PR affiliations."""

    @abstractmethod
    def _fetch_info(self) -> list[dict]:
        """Download general package info."""

    @abstractmethod
    def _fetch_overview(self) -> list[dict]:
        """Download all info from repository screening."""

    @abstractmethod
    def _fetch_dependents(self, dependent_type: str, max_pages: int) -> tuple[list[Dependent], bool]:
        """Download the repositories that depend on this one, and tell whether the list is complete."""

    def _is_user_bot(self, user: str) -> bool:
        """Allow filter bots from users."""
        return any(u in user for u in self.USER_BOTS)

    @abstractmethod
    def _update_details(self, collection: dict[str, dict], collect_new: dict[str, dict]) -> dict[str, dict]:
        """Download all info if from screening."""

    def fetch_data(self, offline: bool = False) -> None:
        """Get all data - load and update if allowed."""
        logging.info("Fetch requested data...")
        self.data = load_data(path_dir=self.output_path, repo_name=self.repo_name, host=self.HOST_NAME)

        if not offline:
            self.data[self.DATA_KEY_RAW_INFO] = self._fetch_info()
            overview = self._fetch_overview()
            overview = {str(i["number"]): i for i in overview}

            self.data[self.DATA_KEY_RAW_TICKETS] = self._update_details(
                self.data.get(self.DATA_KEY_RAW_TICKETS, {}), overview
            )
            if self.outdated > 0:
                logging.warning(
                    "Updating from host was not completed, some of following steps may fail or being incorrect."
                )
            self.preprocess_data()

            save_data(self.data, path_dir=self.output_path, repo_name=self.repo_name, host=self.HOST_NAME)
        # take the saved date
        self.timestamp = self.data.get("updated_at")

    def fetch_dependents(self, dependent_type: str, max_pages: int) -> None:
        """Download the dependents of one type and store them in the cache, next to the issues and pull requests.

        Args:
            dependent_type: `repository` or `package`
            max_pages: number of pages to read at most
        """
        dependents, is_complete = self._fetch_dependents(dependent_type, max_pages)
        # load after the slow download and only then, so that a failed one leaves the cache alone
        self.data = load_data(path_dir=self.output_path, repo_name=self.repo_name, host=self.HOST_NAME)
        self.data.setdefault(self.DATA_KEY_DEPENDENTS, {})[dependent_type] = {
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "is_complete": is_complete,
            "items": [asdict(dependent) for dependent in dependents],
        }
        save_data(self.data, path_dir=self.output_path, repo_name=self.repo_name, host=self.HOST_NAME, keep_stamps=True)

    def preprocess_data(self) -> None:
        """Some pre-processing of raw data."""
        raw_tickets = self.data[self.DATA_KEY_RAW_TICKETS].values()
        self.data[self.DATA_KEY_SIMPLE] = self._convert_to_simple(raw_tickets)
        self.data[self.DATA_KEY_COMMENTS] = self._convert_comments_timeline(raw_tickets)

    def set_time_period(self, date_from: str = None, date_to: str = None) -> None:
        """Set optional time window for selections.

        Args:
            date_from: date/time for period start
            date_to: date/time for period ends
        """
        date_from = convert_date(date_from)
        if date_from:
            self.datetime_from = date_from
        date_to = convert_date(date_to)
        if date_to:
            self.datetime_to = date_to

    def _is_in_time_period(self, dt) -> bool:
        """Check if particular date is in in range"""
        return is_in_time_period(dt, datetime_from=self.datetime_from, datetime_to=self.datetime_to)
