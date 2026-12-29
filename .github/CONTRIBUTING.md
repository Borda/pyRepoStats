# Contributing

Any help or suggestions are welcome, whatever your experience. Please follow our [Code of Conduct](CODE_OF_CONDUCT.md).

- **Questions and ideas**: use [Discussions](https://github.com/Borda/pyRepoStats/discussions), the Q&A category is the place for usage help.
- **Bugs and feature requests**: open an [issue](https://github.com/Borda/pyRepoStats/issues/new/choose).
- **Security problems**: report them privately, as the [security policy](SECURITY.md) says, never in a public issue.
- **Typos and small documentation fixes**: open a pull request directly.

This guide is the master document for the project rules. [AGENTS.md](../AGENTS.md) repeats the main ones as one line each for coding agents: change a rule here first, then its line there. Configuration files (`pyproject.toml`, `.pre-commit-config.yaml`, `action.yml`, `.github/workflows/`) outrank both guides. If they disagree, trust the configuration and tell us.

## Development setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e . -r tests/requirements.txt pre-commit
pre-commit install
SHOW_FIGURE=0 pytest tests src
```

The project needs Python 3.12 or newer. Linting and formatting are pinned in `.pre-commit-config.yaml` and run on every commit; run them by hand with `pre-commit run --all-files`.

## Project structure

| Path                      | Content                                                                                         |
| ------------------------- | ----------------------------------------------------------------------------------------------- |
| `src/repo_stats/`         | the `repostat` command: `scrape`, `analyze` and `fetch_repo_dependents`, the cache, the reports |
| `src/repo_stats/hosts/`   | the readers of Git hosts, today only GitHub                                                     |
| `src/repo_stats/metrics/` | the code behind the repo stats action, on the standard library only                             |
| `action.yml`              | the action, which starts `repo_stats.metrics`                                                   |
| `.github/workflows/`      | CI, and `publish-stats.yml`, the reusable workflow that other repositories call                 |
| `.github/scripts/`        | scripts that the workflows run                                                                  |
| `examples/`               | an example workflow for users of the action                                                     |
| `tests/`                  | tests of the command, and of the action in `tests/metrics/`                                     |
| `docs/`                   | pages of the documentation site; `mkdocs.yml` holds the navigation                              |

## Reporting bugs

1. Search the existing issues first.
1. Give the smallest command, options or workflow that shows the problem.
1. Name your operating system, Python version and `repo-stats` version, or the ref the action is pinned to.
1. Say what you expected and what happened, with the full error message.

Remove tokens and private repository data from logs and cache files before you attach them.

## Fixing bugs

1. Reproduce the bug.
1. Write a test that fails because of it.
1. Fix the cause until the test passes, and keep the change to that bug.
1. Run the whole test suite.

## Proposing features

Open an issue and wait for a maintainer to agree before you write the code; a feature without that agreement may be declined. Describe the problem, who has it, and the smallest change that would solve it.

A feature comes with its documentation and with tests for the normal case, for the errors it can raise, and for the edge cases, such as an empty repository or a missing package.

## Branch names

Use `<type>/<issue number>-<description>`, and leave the number out when there is no issue. The types are `fix`, `feat`, `docs`, `refactor`, `test`, `ci` and `chore`, for example `fix/123-empty-timeline` or `docs/trim-readme`.

## Pull requests

- **One pull request, one logical change.** Split large work into parts that can be reviewed on their own.
- **A refactor changes the source or the tests, not both**, so that the unchanged side proves the other. The exception is a bug it uncovers: fix it with a test that fails without the fix, and describe it.
- **Existing assertions change only when that behavior is what the pull request changes.**
- **Link the issue** with `Fixes #123`, or `Relates to #123` when it should stay open.
- **Update the documentation** that describes what you changed, see [Documentation](#documentation).
- **Update `CHANGELOG.md`** when users can notice the change. Add the entry once the pull request has a number, link that number, and put it under `## Unreleased` at the top (create the heading if a release removed it) in one of the sections used there: `🚀 Added`, `⚠️ Breaking Changes`, `🌱 Changed`, `🔧 Fixed` or `🔒 Security`. Changes only to tests, CI, internal structure or contributor guides need no entry.
- **Never commit secrets**, such as tokens or `.env` files.

If you cannot finish a pull request, say so, and somebody else can take it over.

## Coding standards

Prefer the simplest change that solves the real case.

- **Type hints and a docstring** on every new function in `src/`. Use Google style sections (`Args:`, `Returns:`, `Raises:`) where the signature does not say enough.
- **Comments say why**, not what: a hidden constraint, a workaround, a choice that looks odd. After a change, correct the comments and docstrings around it that describe the old behavior.
- **Catch specific exceptions**, never with a bare `except:`. A last-resort `except Exception` belongs only where a failure must be turned into a safe message, with a comment that says so.
- **Do not add a helper for one line with one caller**, unless it guards a rule that is easy to get wrong. Look first for an existing function that a small change would let cover both cases.
- **Do not leave code that only tests use.** Everything in `src/` is reachable from the command, from the action or from another public entry point.
- **A new branch or option needs a user** who can really meet that case.

These rules protect the users of the package:

- **`repo_stats.metrics` uses the standard library only.** The action starts it with `python3 -I -S`, without installing anything, so an import of another package, or of a `repo_stats` module that needs one, breaks every user of the action. This covers `repo_stats/__init__.py` too.
- **New runtime dependencies of the command need agreement first**, and a stated minimum version in `pyproject.toml`; CI also tests with the lowest versions.
- **Never print a token**, nor the text of an exception that may carry one.
- **Keep stored data readable.** Users keep the JSON cache of `scrape` and the history inside their SVG between versions, and much of that history cannot be fetched again. A change of either format still reads the old one, with a test that loads it.
- **Treat what comes from outside as untrusted**: action inputs, API answers and the content of an existing SVG. In workflows, pass such values to a script through `env`, not with `${{ }}` inside `run`.
- **Workflows ask for the lowest permissions** that work.

## Writing tests

- **Keep tests simple and reliable.** Each test checks one behavior, with only the setup it needs.
- **Test behavior at run time.** Run the code, the action or the command and assert what it does. Do not add a test that only reads a file and repeats what is written there, such as a test that a workflow, `action.yml`, a config file or a doc contains a certain key, step, input or text, or one that scans source for imports. Run the thing instead (a CI job runs the action, a launch test runs the entry point) and assert the effect. A check of file text with no run behind it belongs in a pre-commit hook, not in pytest.
- **Assert the result a user relies on.** A test that only checks that nothing crashed, or that a list is empty, also passes for code that did nothing.
- **Cover real or plausible cases**, not a branch for its own sake. If no user can reach a branch, delete the branch.
- **Merge similar tests with parametrization.** When cases differ only in data, write one test with `@pytest.mark.parametrize` instead of copies or a loop in the test body. Before you add a test, look for one that a new `pytest.param(..., id="...")` would extend.
- **Apply static mocks as decorators**, for example `@mock.patch("repo_stats.cli.SHOW_FIGURES", False)`. Use a `with mock.patch(...)` block only when the replacement depends on a fixture or a parameter, and `monkeypatch` for environment variables and the working directory.
- **Stay offline.** Tests use the stored fixture, mocks or a local stand-in server, never the real GitHub or PyPI Stats.
- **Import at the top of the file**, not inside a test.
- **Prune overengineering.** Do not add helpers, abstractions or cases that protect nothing new, and remove the ones you find.
- **Parse XML with `defusedxml`**, not `xml.etree.ElementTree`.

## Documentation

`README.md` is a short overview; the details live in `docs/`. Link to them instead of copying long passages. Update these together with the code:

| Change                                 | Update                                                                                    |
| -------------------------------------- | ----------------------------------------------------------------------------------------- |
| option of a `repostat` command         | `docs/usage.md`                                                                           |
| output file or environment variable    | `docs/reference.md`                                                                       |
| token lookup                           | `docs/authentication.md`                                                                  |
| input or output of the action          | `action.yml`, `docs/action.md`, and the run in `.github/workflows/ci_action.yml`          |
| input of `publish-stats.yml`           | `docs/action-publishing.md`                                                               |
| change that users must react to        | `docs/upgrading.md`                                                                       |
| file or folder added, moved or removed | [Project structure](#project-structure), and every page or guide that names the old place |

- **Write plain English**: short sentences, sentence case in headings, and only claims that the code backs.
- **Link to files of this repository with relative paths**, not full GitHub addresses. For this guide, the site build turns them into links to GitHub.
- **Add a new page to `nav` in `mkdocs.yml`.** When you move or rename a page or a heading, fix every link to it.
- **This guide is also a page of the site.** Do not use GitHub alerts or checkboxes here, which the site does not render.

## Building these docs

```bash
uv run --only-group docs mkdocs serve
```

Before you push, check that `uv run --only-group docs mkdocs build --strict` passes; CI runs the same command.

To enable publication, set the repository’s Pages source to **GitHub Actions** under **Settings → Pages → Build and deployment**. After that, a successful build on a push to `main` deploys the site.

## Reviewing pull requests

Anyone may review. Check the behavior first, then the tests, the documentation and the changelog, and back each finding with a case that fails. Coding agents follow the [code review skill](skills/code-review/SKILL.md).

## Releasing

The examples pin the action to a release tag. Update them together with the version in `src/repo_stats/__about__.py`; `git grep -n "pyRepoStats.*@v"` lists every place. In `CHANGELOG.md`, replace the `Unreleased` heading with the version and the date.
