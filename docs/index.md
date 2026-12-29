# Repository Stats

Who actually keeps an open-source project alive? This project answers with numbers Git alone cannot give you, using two tools that work on their own: the `repostat` command and the [repo stats action](action.md).

## Contribution reports

`repostat` collects issues, pull requests and their comments from GitHub, caches them locally, and turns them into per-user summaries and contribution timelines.

![How repostat works: GitHub API, scrape, JSON cache, analyze, outputs](images/how-it-works.svg)

- cumulative **caching**: the first scrape downloads everything, later runs fetch only what changed
- collection of **overall user contributions** to issues/PRs (opened, merged, commented)
- visualization of **aggregated timeline** of past contributions as PDF, PNG or SVG
- list of **dependents**: the repositories and packages that depend on a project, with their stars and forks
- **zero-config authentication**: reuses your `gh auth login` session, no token to copy around

## Repo stats action

The GitHub Action records the stars, the Used by count and the PyPI downloads of a repository in one SVG that holds its own history:

![Sample repo stats](images/repo-stats-sample.svg)

## Where to go next

- [Getting started](getting-started.md): install the package and run your first scrape
- [Authentication](authentication.md): how `repostat` finds a GitHub token
- [How it works](how-it-works.md): incremental scraping and noise filtering
- [Usage](usage.md): reporting options for `analyze`, with examples and the command for viewing all options
- [Reference](reference.md): output files and environment variables
- [Repo stats action](action.md): inputs, outputs, colors and what the numbers mean
- [Publishing the repo stats](action-publishing.md): reusable workflow, schedules and recipes
- [Upgrading from v0.1.7](upgrading.md): new commands, old caches and older SVG files
- [Contributing](contributing.md): development setup and where to ask questions
