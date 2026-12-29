"""Check that the inputs of the ``styled`` run of ``ci_action.yml`` reached the file it wrote."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from repo_stats.metrics.state import parse_state

svg = Path("out/styled.svg").read_text(encoding="utf-8")
for wanted in ("Widget numbers", "#123456", "#234567", "#345678", ".bg{fill:transparent}", "prefers-color-scheme"):
    assert wanted in svg, f"missing from the file: {wanted}"

state = parse_state(svg)
assert state.frequency.value == "day", state.frequency
assert state.package == "acme-widget", state.package
assert state.history[-1].stars == 101, "the token input did not reach the request"
