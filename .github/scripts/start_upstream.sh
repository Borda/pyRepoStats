#!/usr/bin/env bash
# Start the stand-in for GitHub and PyPI Stats in the background and point the later steps of `ci_action.yml` at it.
set -eo pipefail
python3 -I action-under-test/tests/action_upstream.py upstream-port.txt &
server=$!
for _ in $(seq 50); do
  test -s upstream-port.txt && break
  kill -0 "$server" || { echo "the stand-in upstream exited before it was ready" >&2; exit 1; }
  sleep 0.2
done
test -s upstream-port.txt
echo "REPO_STATS_TEST_GITHUB_API_URL=http://127.0.0.1:$(cat upstream-port.txt)" >> "$GITHUB_ENV"
echo "REPO_STATS_TEST_PYPISTATS_URL=http://127.0.0.1:$(cat upstream-port.txt)" >> "$GITHUB_ENV"
echo "REPO_STATS_TEST_DEPENDENTS_URL=http://127.0.0.1:$(cat upstream-port.txt)" >> "$GITHUB_ENV"
