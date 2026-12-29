"""Check the ``output`` input of ``publish-stats.yml`` and pass on one spelling of it.

Runs in the workspace, which holds the repository of the caller in ``stats``, with ``python3 -I -S``.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from repo_stats.metrics.common import MetricsError
from repo_stats.metrics.output import literal_pathspec, resolve_output, set_outputs, workspace_root

try:
    _, path = resolve_output(os.environ["SVG"], workspace_root({"GITHUB_WORKSPACE": "stats"}))
    pathspec = literal_pathspec(path)
except MetricsError as error:
    sys.exit(f"::error::{error}")
set_outputs(os.environ, {"path": path, "pathspec": pathspec})
