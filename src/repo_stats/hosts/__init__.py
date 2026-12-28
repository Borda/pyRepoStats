"""Access to Git hosts: fetching, caching and simplifying their issues and pull requests.

The repo stats action must not import this package: it runs on the standard library only (see ``repo_stats.metrics``).
"""

from repo_stats.hosts.base import Host
from repo_stats.hosts.github import GitHub

__all__ = ["GitHub", "Host"]
