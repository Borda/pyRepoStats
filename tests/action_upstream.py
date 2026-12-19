"""A stand-in for GitHub and PyPI Stats that the action-layer CI job points the action at.

Usage: ``python3 tests/action_upstream.py PORT_FILE``. The server listens on a free loopback port, writes the port to
``PORT_FILE`` and serves one repository, ``acme/widget``, one package, ``acme-widget``, and its dependents page until it
is killed. The standard library is enough, so a runner needs no install.

The repository has 100 stars, or 101 for a request carrying the token ``stand-in-token``, so the job can tell that the
token input reached the run.
"""

import json
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DEPENDENTS = "/acme/widget/network/dependents"


def pypistats_body() -> str:
    """Build a report with a row per day for the last 400 days, ending today."""
    today = datetime.now(UTC).date()
    rows = [
        {"category": "without_mirrors", "date": (today - timedelta(days=age)).isoformat(), "downloads": 10}
        for age in range(400, -1, -1)
    ]
    return json.dumps({"package": "acme-widget", "type": "overall_downloads", "data": rows})


class Handler(BaseHTTPRequestHandler):
    """Answer the three requests a run makes."""

    def do_GET(self) -> None:  # name fixed by the base class
        """Serve a body by path, or 404."""
        path = self.path.split("?")[0]
        stars = 101 if self.headers.get("Authorization") == "Bearer stand-in-token" else 100
        bodies = {
            "/repos/acme/widget": json.dumps(
                {
                    "id": 4242,
                    "full_name": "acme/widget",
                    "stargazers_count": stars,
                    "created_at": "2020-01-01T00:00:00Z",
                }
            ),
            "/api/packages/acme-widget/overall": pypistats_body(),
            DEPENDENTS: f'<a href="{DEPENDENTS}?dependent_type=REPOSITORY">7 Repositories</a>',
        }
        body = bodies.get(path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len((body or "").encode())))
        self.end_headers()
        self.wfile.write((body or "").encode())

    def log_message(self, *args: object) -> None:
        """Keep the job log quiet."""


def main() -> None:
    """Start the server and publish its port."""
    server = HTTPServer(("127.0.0.1", 0), Handler)
    Path(sys.argv[1]).write_text(str(server.server_address[1]), encoding="utf-8")
    server.serve_forever()


if __name__ == "__main__":
    main()
