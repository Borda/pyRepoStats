"""Fixtures of the metrics tests: a local HTTP server standing in for GitHub, PyPI Stats and the dependents page."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import defusedxml.ElementTree as ET
import pytest
import yaml

import repo_stats
from repo_stats.metrics import main
from repo_stats.metrics.state import State, parse_state

#: The action supports Linux runners only; these cases rely on POSIX file-system behavior.
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX-only file-system behavior")

#: Root of the checkout, which is where ``action.yml`` lives.
ACTION_PATH = Path(repo_stats.__file__).parent.parent.parent


def load_yaml(path: Path) -> dict:
    """Read a workflow or action file; YAML 1.1 reads the key ``on`` as ``True``, so it is renamed back."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {("on" if key is True else key): value for key, value in document.items()}


def action_command() -> str:
    """Return the shell command of the one step of ``action.yml``."""
    (step,) = load_yaml(ACTION_PATH / "action.yml")["runs"]["steps"]
    return step["run"]


def launch(env: dict[str, str], cwd: Path, bin_dir: Path) -> subprocess.CompletedProcess[str]:
    """Run the command of the action step in bash, with ``python3`` on ``PATH`` being this interpreter."""
    bin_dir.mkdir(exist_ok=True)
    link = bin_dir / "python3"
    link.unlink(missing_ok=True)
    link.symlink_to(sys.executable)
    path = os.pathsep.join([str(bin_dir), os.environ.get("PATH", "")])
    return subprocess.run(
        ["bash", "-c", action_command()],
        cwd=cwd,
        env={**env, "PATH": path, "REPO_STATS_ACTION_PATH": str(ACTION_PATH)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


REPO = "acme/widget"
REPO_ID = 4242
PACKAGE = "acme-widget"
DEPENDENTS_PATH = "/acme/widget/network/dependents"

#: Weeks of a v1 file as (start, stars, new_stars, downloads, used_by).
V1_WEEKS = [
    (date(2026, 10, 19), 50, None, 999, None),
    (date(2026, 10, 26), 60, 10, 999, 5),
    (date(2026, 11, 2), 75, 15, 999, 6),
]


@dataclass
class Reply:
    """One scripted HTTP reply."""

    status: int = 200
    body: bytes | str = b""
    headers: dict[str, str] = field(default_factory=dict)


class FixtureServer:
    """Serves scripted replies per request path and records every request it receives."""

    def __init__(self) -> None:
        """Start listening on a free loopback port."""
        self.replies: dict[str, list[Reply]] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                queue = outer.replies.get(self.path) or outer.replies.get(self.path.split("?")[0]) or []
                reply = queue[0] if len(queue) == 1 else queue.pop(0) if queue else Reply(404, b"404")
                body = reply.body.encode() if isinstance(reply.body, str) else reply.body
                self.send_response(reply.status)
                for key, value in reply.headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        """Base URL of the server."""
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def reply(self, path: str, *replies: Reply) -> None:
        """Script the replies for a path; the last one repeats."""
        self.replies[path] = list(replies)

    def count(self, prefix: str) -> int:
        """Count the requests whose path starts with ``prefix``."""
        return sum(1 for path, _ in self.requests if path.startswith(prefix))

    def close(self) -> None:
        """Stop the server."""
        self.httpd.shutdown()
        self.httpd.server_close()


def github_payload(stars: int, *, repo_id: int = REPO_ID, name: str = REPO) -> Reply:
    """Build a GitHub REST reply."""
    return Reply(body=json.dumps({"id": repo_id, "full_name": name, "stargazers_count": stars}))


def dependents_page(count: str, path: str = DEPENDENTS_PATH) -> Reply:
    """Build a dependents page reply carrying the ``N Repositories`` label."""
    return Reply(body=f'<a href="{path}?dependent_type=REPOSITORY"><svg></svg> {count} Repositories</a>')


def pypistats_payload(
    first: date, last: date, *, per_day: int = 10, skip: set[date] | None = None, package: str = PACKAGE
) -> Reply:
    """Build a PyPI Stats reply with a row per day from ``first`` to ``last``, except the ``skip`` days."""
    rows, day = [], first
    while day <= last:
        if day not in (skip or set()):
            rows.append({"category": "without_mirrors", "date": day.isoformat(), "downloads": per_day})
        day += timedelta(days=1)
    return Reply(body=json.dumps({"package": package, "type": "overall_downloads", "data": rows}))


def v1_svg(repository: str, package: str, weeks: list[tuple[date, int, int | None, int, int | None]]) -> str:
    """Write a file in the source generator's v1 layout; ``weeks`` are (start, stars, new_stars, downloads, used_by)."""
    history = []
    for start, stars, new_stars, downloads, used_by in weeks:
        item = {
            "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
            "stars_total": stars,
            "new_stars": new_stars,
            "downloads": downloads,
        }
        if used_by is not None:
            item["used_by"] = used_by
        history.append(item)
    payload = {"schema_version": 1, "repository": repository, "package": package, "history": history}
    body = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    element = f'<metadata id="weekly-metrics-state">{body}</metadata>'
    return f'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg">{element}</svg>\n'


@dataclass
class Harness:
    """A server plus a workspace; ``run`` calls the entry point in-process."""

    server: FixtureServer
    workspace: Path
    extra_env: dict[str, str] = field(default_factory=dict)

    @property
    def svg(self) -> Path:
        """Default output file."""
        return self.workspace / "assets" / "repo-stats.svg"

    def read_svg(self) -> str:
        """Read the default output file."""
        return self.svg.read_text(encoding="utf-8")

    def write_svg(self, content: str) -> None:
        """Place a prior file at the default output."""
        self.svg.parent.mkdir(parents=True, exist_ok=True)
        self.svg.write_text(content, encoding="utf-8")

    def state(self) -> State:
        """Parse the output file as XML (it must be well-formed) and return its state."""
        text = self.read_svg()
        ET.fromstring(text)
        return parse_state(text)

    def summary(self) -> str:
        """Read the step summary."""
        return (self.workspace / "_summary.md").read_text(encoding="utf-8")

    def env(self, **overrides: str) -> dict[str, str]:
        """Build the environment of one run."""
        env = {
            "GITHUB_WORKSPACE": str(self.workspace),
            "GITHUB_OUTPUT": str(self.workspace / "_output.txt"),
            "GITHUB_STEP_SUMMARY": str(self.workspace / "_summary.md"),
            "REPO_STATS_TEST_GITHUB_API_URL": self.server.url,
            "REPO_STATS_TEST_PYPISTATS_URL": self.server.url,
            "REPO_STATS_TEST_DEPENDENTS_URL": self.server.url,
            "REPO_STATS_REPOSITORY": REPO,
            "REPO_STATS_TOKEN": "t0ken",
        }
        env.update(self.extra_env)
        env.update(overrides)
        return env

    def run(self, *argv: str, today: str = "2026-11-18", **env: str) -> int:
        """Run the entry point and return its exit code."""
        return main([*argv, "--today", today], self.env(**env))

    def outputs(self) -> dict[str, str]:
        """Read the last step outputs."""
        path = self.workspace / "_output.txt"
        found: dict[str, str] = {}
        if not path.exists():
            return found
        lines = path.read_text(encoding="utf-8").splitlines()
        index = 0
        while index < len(lines):
            name, _, delimiter = lines[index].partition("<<")
            found[name] = lines[index + 1]
            assert lines[index + 2] == delimiter
            index += 3
        path.unlink()
        return found

    def script_ok(
        self,
        stars: int = 100,
        used_by: str = "7",
        downloads_from: date = date(2026, 6, 1),
        downloads_to: date = date(2026, 11, 17),
    ) -> None:
        """Script a healthy upstream."""
        self.server.reply(f"/repos/{REPO}", github_payload(stars))
        self.server.reply(DEPENDENTS_PATH, dependents_page(used_by))
        self.server.reply(f"/api/packages/{PACKAGE}/overall", pypistats_payload(downloads_from, downloads_to))


def adopt(harness: Harness, svg: str, *argv: str, today: str = "2026-11-18") -> int:
    """Place a v1 file at ``output`` and run."""
    harness.write_svg(svg)
    return harness.run(f"--package={PACKAGE}", *argv, today=today)


@pytest.fixture
def server() -> Iterator[FixtureServer]:
    """Local HTTP server."""
    instance = FixtureServer()
    yield instance
    instance.close()


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the single Used by retry instant."""
    monkeypatch.setattr("repo_stats.metrics.sources._RETRY_DELAY_SECONDS", 0.0)


@pytest.fixture
def harness(server: FixtureServer, tmp_path: Path) -> Harness:
    """Server plus a temporary workspace."""
    return Harness(server, tmp_path)
