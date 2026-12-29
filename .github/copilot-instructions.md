# Copilot instructions

Follow [AGENTS.md](../AGENTS.md): it states the main rules and names the sections of the [contributing guide](CONTRIBUTING.md) to read for each kind of task. This file only adds what Copilot needs when it has loaded nothing else.

For reviews, use the [code review skill](skills/code-review/SKILL.md) and stay read-only.

## Overview

pyRepoStats holds two tools for Python 3.12 or newer:

- **`repostat`** (`src/repo_stats/`) collects issues, pull requests and comments from GitHub into a JSON cache and turns them into reports.
- **Repo stats action** (`action.yml`, `src/repo_stats/metrics/`) records the stars, the Used by count and the PyPI downloads of a repository in one SVG that holds its own history.

## Critical constraints

- `repo_stats.metrics` and `repo_stats/__init__.py` import the standard library only.
- Old caches and old SVG files stay readable.
- Tokens, and exception text that may carry one, are never printed.
- A bug fix starts with a failing test, and tests never call the real GitHub or PyPI Stats.
- New functions in `src/` have type hints and a docstring.
