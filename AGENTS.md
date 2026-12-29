# AGENTS.md

The [contributing guide](.github/CONTRIBUTING.md) is the master document and wins if the two disagree. This file loads into every agent session, so it states the main rules as one line each. The linked sections hold the details and are just as binding.

## Read before you act

Open the sections that match the task before you start:

- **Edit `src/`** → [Coding standards](.github/CONTRIBUTING.md#coding-standards), [Project structure](.github/CONTRIBUTING.md#project-structure)
- **Fix a bug** → [Fixing bugs](.github/CONTRIBUTING.md#fixing-bugs)
- **Add or change tests** → [Writing tests](.github/CONTRIBUTING.md#writing-tests)
- **Change an option, an action input or an output** → [Documentation](.github/CONTRIBUTING.md#documentation)
- **Edit `README.md` or `docs/`** → [Documentation](.github/CONTRIBUTING.md#documentation)
- **Open a pull request** → [Pull requests](.github/CONTRIBUTING.md#pull-requests), [Branch names](.github/CONTRIBUTING.md#branch-names)
- **Review a pull request or a diff** → [code review skill](.github/skills/code-review/SKILL.md); a review is read-only
- **Prepare a release** → [Releasing](.github/CONTRIBUTING.md#releasing)

Configuration files (`pyproject.toml`, `.pre-commit-config.yaml`, `action.yml`, `.github/workflows/`) outrank the guides. When they disagree, trust the configuration, report both places, and let the maintainers decide on the update.

## Commands

```bash
pip install -e . -r tests/requirements.txt pre-commit
SHOW_FIGURE=0 pytest tests src
pre-commit run --all-files
uv run --only-group docs mkdocs build --strict
```

## Rules

### Code

- **`repo_stats.metrics` uses the standard library only**, and so does `repo_stats/__init__.py`: the action runs them with `python3 -I -S` and installs nothing.
- **Keep stored data readable**: a change of the JSON cache or of the state inside the SVG still reads the old format, with a test.
- **Never print a token**, nor exception text that may carry one.
- **Outside data is untrusted**: action inputs, API answers, existing SVG files; workflows pass such values to scripts through `env`.
- **No new runtime dependency** without maintainer agreement.
- **Type hints and a docstring** on every new function in `src/`; comments say why, and stale ones are corrected.
- **No bare `except:`**; a last-resort `except Exception` needs a comment with its reason.
- **Smallest change that solves the real case**: no helper for one line with one caller, no code that only tests use, no branch without a user.

### Tests

- **Bug fixes start with a failing test.**
- **Test behavior at run time**, never the text of a file.
- **Assert the result a user relies on**, not that nothing crashed.
- **Parametrize before you add a test**, with `pytest.param(..., id="...")`.
- **Static mocks are decorators**, imports are at the top of the file, and XML is parsed with `defusedxml`.
- **Stay offline**: no test calls the real GitHub or PyPI Stats.

### Workflow

- **New features need maintainer agreement first**, in an issue.
- **One logical change per pull request**; a refactor changes the source or the tests, not both.
- **Existing assertions change only** when that behavior is what the pull request changes.
- **`CHANGELOG.md`**: add an entry under `## Unreleased` with the pull request link once its number is known, only for changes users can notice.
- **Documentation changes with the code**, in the same pull request.
- **Never commit secrets.** Report security problems as the [security policy](.github/SECURITY.md) says, never in a public issue or pull request.
