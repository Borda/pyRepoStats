"""
Copyright (C) 2020-2021 Jiri Borovec <...>
"""

import logging
import shutil
import subprocess

import pandas as pd
from github import Auth, GithubException, GithubRetry, RateLimitExceededException
from github import Github as GithubAPI
from requests.exceptions import RequestException
from tqdm import tqdm

from repo_stats.hosts.base import Host
from repo_stats.hosts.code_search import search_dependents
from repo_stats.hosts.dependents import Dependent, DependentsList, fetch_dependents


class GitHub(Host):
    """Specific implementation for GitHub host.

    see: https://docs.github.com/en/free-pro-team@latest/rest/overview/endpoints-available-for-github-apps
    """

    #: host name, server
    HOST_NAME = "github"
    #: if host provides direct link to user
    USER_URL_TEMPLATE = "[%(user)s](https://github.com/%(user)s)"
    #: name to the host
    URL_API = "https://api.github.com/repos"
    #: OS env. variable for getting Token
    OS_ENV_AUTH_TOKEN = "GH_API_TOKEN"
    #: variables used by `gh` and GitHub Actions, tried after `GH_API_TOKEN`
    OS_ENV_AUTH_TOKEN_FALLBACKS = ("GITHUB_TOKEN", "GH_TOKEN")
    #: hint/explanation what happened
    API_LIMIT_MESSAGE = """
Request failed, probably you have reached free/personal request's limit...
Log in once with `gh auth login` (picked up automatically) or set `GH_API_TOKEN` / `GITHUB_TOKEN`,
see https://developer.github.com/v3/#rate-limiting
"""
    #: define bot users as name pattern
    USER_BOTS = (
        "codecov",
        "pep8speaks",
        "stale",
        "[bot]",
    )
    #: Wait time for URL reply in seconds
    REQUEST_TIMEOUT = 15
    #: Items in a row that may fail to connect; PyGithub retries each one for minutes before it gives up
    MAX_TRANSPORT_FAILURES = 3
    #: Longest wait in seconds for a request limit to reset; a longer one ends the run, so the finished items are saved
    MAX_LIMIT_WAIT = 60

    def __init__(
        self,
        repo_name: str,
        output_path: str,
        auth_token: str | None = None,
        min_contribution: int = 3,
        resolve_auth: bool = True,
    ):
        super().__init__(
            repo_name=repo_name,
            output_path=output_path,
            auth_token=auth_token,
            min_contribution=min_contribution,
            resolve_auth=resolve_auth,
        )
        # Initialize PyGithub client with the token resolved by the base class (argument, env or `gh` CLI)
        auth = Auth.Token(self.auth_token) if self.auth_token else None
        self.github_client = GithubAPI(
            auth=auth,
            timeout=self.REQUEST_TIMEOUT,
            per_page=100,
            retry=GithubRetry(max_rate_limit_wait=self.MAX_LIMIT_WAIT),
        )
        self.repo = None
        #: the host refused further requests in this run
        self.api_limit_reached = False

    def _token_from_cli(self) -> str | None:
        """Reuse the session of `gh auth login`; the token is read in-process and never printed, logged or stored."""
        gh_exe = shutil.which("gh")
        if not gh_exe:
            return None
        try:
            # list args, no shell: the token goes through a pipe, never through argv, history or a file
            out = subprocess.run(
                [gh_exe, "auth", "token", "--hostname", "github.com"],
                capture_output=True,
                text=True,
                timeout=10,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() or None if out.returncode == 0 else None

    def _fetch_info(self) -> list[dict]:
        """Download general package info."""
        try:
            # Lazily initialize repo if needed
            if self.repo is None:
                self.repo = self.github_client.get_repo(self.repo_name)

            # Return basic repository information as list to match base class interface
            return [
                {
                    "name": self.repo.name,
                    "full_name": self.repo.full_name,
                    "description": self.repo.description,
                    "stargazers_count": self.repo.stargazers_count,
                    "forks_count": self.repo.forks_count,
                    "open_issues_count": self.repo.open_issues_count,
                }
            ]
        except GithubException as e:
            logging.error(f"Failed to fetch repo info: {e}")
            return []

    def _fetch_overview(self) -> list[dict]:
        """Fetch all issues from a given repo using listing per pages."""
        items = []
        try:
            # Lazily initialize repo if needed
            if self.repo is None:
                self.repo = self.github_client.get_repo(self.repo_name)

            # Get all issues (includes PRs)
            issues = self.repo.get_issues(state="all")
            total = issues.totalCount

            with tqdm(desc="Requesting issue/PR overview", total=total) as pbar:
                for issue in issues:
                    # Convert PyGithub Issue object to dict format
                    item = {
                        "number": issue.number,
                        "html_url": issue.html_url,
                        "url": issue.url,
                        "state": issue.state,
                        "title": issue.title,
                        "user": {"login": issue.user.login} if issue.user else {"login": "unknown"},
                        "created_at": issue.created_at.isoformat() if issue.created_at else None,
                        "updated_at": issue.updated_at.isoformat() if issue.updated_at else None,
                        "closed_at": issue.closed_at.isoformat() if issue.closed_at else None,
                        "comments": issue.comments,  # This is just the count initially
                        "comments_url": issue.comments_url,
                    }

                    # Add PR-specific fields if it's a pull request; decide by the URL, because the listing has no
                    # `pull_request` for a plain issue and reading it makes PyGithub send one more request
                    if _is_pull_request(item):
                        item["pull_request"] = {
                            "url": issue.pull_request.url,
                            "html_url": issue.pull_request.html_url,
                        }

                    items.append(item)
                    pbar.update(1)

        except GithubException as e:
            if e.status in (403, 429):
                self.api_limit_reached = True
                logging.error(self.API_LIMIT_MESSAGE)
                exit(self.API_LIMIT_MESSAGE)
            raise

        return items

    def fetch_dependents(self, dependent_type: str, max_pages: int | None) -> DependentsList:
        """Read the public dependents pages, which need no token."""
        return fetch_dependents(self.repo_name, dependent_type, max_pages)

    def check_token(self) -> None:
        """Send one request that costs nothing, so that a refused token does not end a long run."""
        self.github_client.get_rate_limit()

    def search_dependents(self, packages: list[str], max_pages: int | None) -> list[Dependent]:
        """Search public code for repositories that require one of the Python packages; this needs a token."""
        return search_dependents(self.github_client.requester, self.repo_name, packages, max_pages)

    def _request_comments(self, issue_number: int) -> list:
        """Request all comments from the issue life-time."""
        issue = self.repo.get_issue(issue_number)
        comments = []
        for comment in issue.get_comments():
            comments.append(
                {
                    "id": comment.id,
                    "user": {"login": comment.user.login} if comment.user else {"login": "unknown"},
                    "body": comment.body,
                    "created_at": comment.created_at.isoformat() if comment.created_at else None,
                    "updated_at": comment.updated_at.isoformat() if comment.updated_at else None,
                }
            )
        return comments

    def _request_detail_pr(self, pr_number: int) -> dict:
        """Request PR status, in particular we want to distinguish between closed and merged ones."""
        pr = self.repo.get_pull(pr_number)
        return {
            "state": "merged" if pr.merged else pr.state,
            "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
            "url": pr.url,
            "html_url": pr.html_url,
        }

    def _update_detail(self, idx_item: tuple[str | int, dict]) -> tuple:
        """Collect the complete item before publishing any PR or comment fields."""
        idx, item = idx_item
        if self.repo is None:
            self.repo = self.github_client.get_repo(self.repo_name)

        number = item["number"]
        details = {}
        reviews = []
        if _is_pull_request(item):
            details = self._request_detail_pr(number)
            reviews = self._request_review_comments(number)
        item.update(details, comments=self._request_comments(number), review_comments=reviews)
        return idx, item

    def _request_review_comments(self, pr_number: int) -> list:
        """Request all review comments from a pull request."""
        pr = self.repo.get_pull(pr_number)
        review_comments = []
        for comment in pr.get_review_comments():
            review_comments.append(
                {
                    "id": comment.id,
                    "user": {"login": comment.user.login} if comment.user else {"login": "unknown"},
                    "body": comment.body,
                    "created_at": comment.created_at.isoformat() if comment.created_at else None,
                    "updated_at": comment.updated_at.isoformat() if comment.updated_at else None,
                }
            )
        return review_comments

    @staticmethod
    def __update_issues_queue(issues: dict[str, dict], issues_new: dict[str, dict]) -> list[str]:
        return [
            idx
            for idx in issues_new
            if (
                idx not in issues
                or not issues[idx]["updated_at"]
                or _dt_update(issues_new, idx) > _dt_update(issues, idx)
            )
        ]

    def _update_details(self, issues: dict[str, dict], issues_new: dict[str, dict]) -> dict[str, dict]:
        """Refresh changed tickets and keep incomplete items queued for the next scrape."""
        self.api_limit_reached = False
        self.outdated = 0
        queue = self.__update_issues_queue(issues, issues_new)
        if not queue:
            logging.info("All issues/PRs are up-to-date")
            return issues

        # items that failed before go last, the longest waiting one first, so none can keep another from being fetched
        queue.sort(key=lambda idx: _failure_order(issues.get(idx, {})))
        last_failure = max(map(_failure_order, issues.values()), default=0)
        transport_failures = 0
        for idx in tqdm(queue, desc="Fetching/update details"):
            failed = False
            if not self.api_limit_reached and transport_failures < self.MAX_TRANSPORT_FAILURES:
                try:
                    _, issues[idx] = self._update_detail((idx, issues_new[idx]))
                except GithubException as error:
                    transport_failures = 0
                    # a plain 403 is a missing permission for this one item, not the limit
                    if isinstance(error, RateLimitExceededException) or error.status == 429:
                        self.api_limit_reached = True
                        logging.warning(self.API_LIMIT_MESSAGE)
                    else:
                        failed = True
                        logging.warning("Failed to fetch #%s: HTTP %s", idx, error.status)
                except RequestException as error:
                    # Exception text can contain credentials. Log only the failure type.
                    logging.warning("Failed to fetch #%s: %s", idx, type(error).__name__)
                    failed = True
                    transport_failures += 1
                    if transport_failures == self.MAX_TRANSPORT_FAILURES:
                        logging.warning("Stopping after %s failures in a row.", transport_failures)
                else:
                    transport_failures = 0
                    continue

            # Preserve previously fetched details for failed and unrequested tickets.
            item = issues.setdefault(idx, issues_new[idx])
            item["updated_at"] = None
            if failed:
                last_failure += 1
                item["fetch_failed"] = last_failure
            self.outdated += 1
        return issues

    @staticmethod
    def __parse_user(field: dict) -> str:
        return field["user"]["login"]

    def _include_comment(self, comment: dict) -> bool:
        """Count non-spam comments by human users in the period they were posted."""
        return (
            not self._is_user_bot(self.__parse_user(comment))
            and self._is_in_time_period(comment["created_at"])
            and not self._is_spam_message(comment["body"])
        )

    def _convert_to_simple(self, issues: list[dict]) -> list[dict]:
        """Aggregate issue/PR affiliations."""

        def _get_commenters(issue) -> list:
            return _unique_list(
                [
                    self.__parse_user(com)
                    for com in issue["comments"] + issue["review_comments"]
                    if self._include_comment(com)
                ]
            )

        return [
            {
                "type": "PR" if _is_pull_request(issue) else "issue",
                "state": issue["state"],
                "author": self.__parse_user(issue),
                "created_at": issue["created_at"],
                "closed_at": issue.get("closed_at"),
                "commenters": _get_commenters(issue),
            }
            for issue in tqdm(issues, desc="Parsing simplified tickets")
            # if fetch fails `comments` is int and `review_comments` is missing
            if isinstance(issue["comments"], list) and isinstance(issue.get("review_comments"), list)
        ]

    def _convert_comments_timeline(self, issues: list[dict]) -> list[dict]:
        """Aggregate comments for all issue/PR affiliations."""

        comments = []
        for item in tqdm(issues, desc="Parsing comments from all repo"):
            # build a new list, extending the cached one would store the review comments again with each update
            item_comments = [
                *(item["comments"] if isinstance(item["comments"], list) else []),
                *item.get("review_comments", []),
            ]
            # caches from before v0.2.0 hold copies of the review comments among the comments
            unique_comments = {_comment_key(cmt): cmt for cmt in item_comments if self._include_comment(cmt)}
            comments += [
                {
                    "parent_type": "PR" if _is_pull_request(item) else "issue",
                    "parent_idx": int(item["number"]),
                    "author": self.__parse_user(cmt),
                    "created_at": cmt["created_at"],
                    "count_at": cmt["created_at"],
                    # keeps comments of one user on one ticket apart when the timeline drops duplicates
                    "comment_idx": idx,
                }
                for idx, cmt in enumerate(unique_comments.values())
            ]
        return comments


def _is_pull_request(item: dict) -> bool:
    """Identify pull requests by the ticket path at the end of the GitHub URL."""
    return item["html_url"].endswith(f"/pull/{item['number']}")


def _failure_order(item: dict) -> int:
    """Rank the last failed fetch of a ticket among all failures, 0 for none.

    >>> _failure_order({}), _failure_order({"fetch_failed": True}), _failure_order({"fetch_failed": 7})
    (0, 1, 7)
    """
    return int(item.get("fetch_failed", 0))  # `True` comes from a cache that only marked the failure


def _comment_key(comment: dict) -> tuple:
    """Identify a comment by its ID, or by its text in a cache saved before the IDs were stored."""
    return comment["user"]["login"], comment["created_at"], comment.get("id", comment["body"])


def _unique_list(arr) -> list:
    return list(set(arr))


def _dt_update(arr, i):
    return pd.to_datetime(arr[i]["updated_at"])
