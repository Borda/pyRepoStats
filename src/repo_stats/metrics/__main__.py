"""Run the metrics generator as ``python -m repo_stats.metrics``."""

import sys

from repo_stats.metrics.run import main

if __name__ == "__main__":
    sys.exit(main())
