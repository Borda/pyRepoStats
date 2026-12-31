# Repository Stats

[![CI testing](https://github.com/Borda/pyRepoStats/actions/workflows/ci_testing.yml/badge.svg?event=push)](https://github.com/Borda/pyRepoStats/actions/workflows/ci_testing.yml)
[![codecov](https://codecov.io/gh/Borda/pyRepoStats/branch/main/graph/badge.svg?token=09H9MDJMXG)](https://codecov.io/gh/Borda/pyRepoStats)
[![CodeFactor](https://www.codefactor.io/repository/github/borda/pyrepostats/badge)](https://www.codefactor.io/repository/github/borda/pyrepostats)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/Borda/pyRepoStats/main.svg)](https://results.pre-commit.ci/latest/github/Borda/pyRepoStats/main)

Who actually keeps an open-source project alive? This project answers with numbers Git alone cannot give you. It has two tools, use either one on its own:

- **`repostat`**, a command that collects issues, pull requests and their comments from GitHub, caches them locally, and turns them into per-user summaries and contribution timelines.
- **Repo stats action**, a GitHub Action that records the stars, the Used by count and the PyPI downloads of a repository in one SVG for your README.

📖 **[Documentation](https://borda.github.io/pyRepoStats/)** · [Changelog](CHANGELOG.md) · [Upgrading from v0.1.7](docs/upgrading.md)

## Contribution reports with `repostat`

![How repostat works: GitHub API, scrape, JSON cache, analyze, outputs](docs/images/how-it-works.svg)

- cumulative **caching**: the first scrape downloads everything, later runs fetch only what changed
- **per-user contributions** to issues and pull requests: opened, merged, commented
- **timelines** by day, week, month or year as CSV and PDF, PNG or SVG
- **dependents**: the repositories and packages that depend on a project, with their stars and forks
- **zero-config authentication**: reuses your `gh auth login` session, no token to copy around

It needs Python 3.12 or newer. The package is not on PyPI yet, install it straight from GitHub:

```bash
pip install https://github.com/Borda/pyRepoStats/archive/main.zip
```

```bash
# 1. log in once, repostat picks the session up automatically
gh auth login

# 2. download the repository data (needs internet)
mkdir -p ./stats
repostat scrape Borda/pyRepoStats --output_path ./stats

# 3. analyze the cache (works offline)
repostat analyze Borda/pyRepoStats --output_path ./stats --users_summary+ "merged PRs" --user_comments+ M
```

An illustrative monthly timeline with sample contribution counts:

![User comments aggregated per month](docs/images/user-comments-monthly.svg)

Read on: [getting started](docs/getting-started.md) · [authentication](docs/authentication.md) · [how it works](docs/how-it-works.md) · [all report options](docs/usage.md) · [output files and environment variables](docs/reference.md)

## Repo stats action

![Repo stats of this repository](https://raw.githubusercontent.com/Borda/pyRepoStats/repo-stats/repo-stats.svg)

The file holds its own history, so no other storage is needed. This workflow updates it and keeps one pull request open with the newest version:

```yaml
name: Repo stats
on:
  schedule:
    - cron: "17 6 * * 1-4"
  workflow_dispatch:

jobs:
  stats:
    permissions:
      contents: write
      pull-requests: write
    uses: Borda/pyRepoStats/.github/workflows/publish-stats.yml@v0.3.0
    with:
      package: <PyPI project name> # optional
```

The repository must allow GitHub Actions to create pull requests (Settings, Actions, General). After the first merge, embed the file with `![Repo stats](assets/repo-stats.svg)`.

Read on: [inputs, colors and what the numbers mean](docs/action.md) · [schedules and publishing recipes](docs/action-publishing.md) · [example workflow with your own steps](examples/repo-stats.yml)

## Contributing

Any help or suggestions are welcome. The [contributing guide](.github/CONTRIBUTING.md) covers the development setup, tests and where to ask questions.
