# Repository Stats

[![CI testing](https://github.com/Borda/pyRepoStats/actions/workflows/ci_testing.yml/badge.svg?event=push)](https://github.com/Borda/pyRepoStats/actions/workflows/ci_testing.yml)
[![codecov](https://codecov.io/gh/Borda/pyRepoStats/branch/main/graph/badge.svg?token=09H9MDJMXG)](https://codecov.io/gh/Borda/pyRepoStats)
[![CodeFactor](https://www.codefactor.io/repository/github/borda/pyrepostats/badge)](https://www.codefactor.io/repository/github/borda/pyrepostats)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/Borda/pyRepoStats/main.svg)](https://results.pre-commit.ci/latest/github/Borda/pyRepoStats/main)

Who actually keeps an open-source project alive? `repostat` answers with numbers Git alone cannot give you: it collects issues, pull requests and their comments from GitHub, caches them locally, and turns them into per-user summaries and contribution timelines.

![How repostat works: GitHub API, scrape, JSON cache, analyze, outputs](./docs/images/how-it-works.svg)

### Highlighted features

- cumulative **caching**: the first scrape downloads everything, later runs fetch only what changed
- collection of **overall user contributions** to issues/PRs (opened, merged, commented)
- visualization of **aggregated timeline** of past contributions as PDF, PNG or SVG
- **zero-config authentication**: reuses your `gh auth login` session, no token to copy around

## Installation

The package is not on PyPI yet, install it straight from GitHub:

```bash
pip install https://github.com/Borda/pyRepoStats/archive/main.zip
```

or from a clone, which is also the way to develop it:

```bash
git clone https://github.com/Borda/pyRepoStats.git
cd pyRepoStats
pip install -e .
```

## Quick start

```bash
# 1. log in once, repostat picks the session up automatically
gh auth login

# 2. download the repository data (needs internet)
mkdir -p ./stats
repostat scrape Borda/pyRepoStats --output_path ./stats

# 3. analyze the cache (works offline)
repostat analyze Borda/pyRepoStats --output_path ./stats --users_summary+ "merged PRs" --user_comments+ M
```

`python -m repo_stats <command> <repository> [options]` is the same CLI. Always pass `--output_path`, otherwise caches and results land in the installation folder, most likely _site-packages_.

## Authentication

Without a token GitHub allows only 60 requests per hour, which is not enough for any real repository. `repostat` looks for a token in this order and uses the first one it finds:

![Token lookup order: argument, GH_API_TOKEN, GITHUB_TOKEN or GH_TOKEN, gh auth token, anonymous](./docs/images/token-resolution.svg)

1. `--auth_token <token>` argument
1. `GH_API_TOKEN` environment variable
1. `GITHUB_TOKEN` or `GH_TOKEN` environment variable, the names used by GitHub Actions and the `gh` CLI
1. the session of the [GitHub CLI](https://cli.github.com/): `repostat` runs `gh auth token` and reads the answer from the pipe
1. anonymous access

The `gh` route is the recommended one. After a single `gh auth login` there is nothing to export or paste. `repostat` never prints the token or writes it to disk; GitHub CLI stores its login in the system credential store when available and can fall back to a plaintext file.

> [!WARNING]
> Prefer the `gh` login or an environment variable over `--auth_token`: a token typed on the command line ends up in your shell history and is visible to other users in the process list.

In GitHub Actions the built-in token is enough for public repositories:

```yaml
- run: |
    mkdir -p ./stats
    repostat scrape ${{ github.repository }} --output_path ./stats
  env:
    GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

## How it works

### Scraping is incremental

The `scrape` command first asks GitHub for the cheap listing of all issues and PRs, then compares the `updated_at` stamp of each item with the cache. Only new or changed items get a detailed request for comments and reviews. The cache is written as `dump-github_<owner>-<repo>.json` in the output folder after fetching and preprocessing. An interrupted run can lose its unsaved progress or leave an incomplete cache if interrupted during the write.

![Incremental cache: only new or changed items are fetched](./docs/images/incremental-cache.svg)

If you hit the API limit midway, the run exits with a message and the progress made so far stays in the cache, so the next `scrape` continues from there.

### Analysis filters out the noise

The `analyze` command reads only the cache. Comments from bots (for example `dependabot[bot]`, `codecov`, `stale`), low-value messages such as "LGTM" or "Thanks", and anything outside the `--date_from` / `--date_to` window are dropped before the numbers are computed.

![Analyze flow: bot, spam and time filters feed per-user bars and a heatmap](./docs/images/analyze-flow.svg)

## Analyze command options

Use `--help` to see every option of each command:

```bash
repostat --help
repostat scrape --help
repostat analyze --help
```

- **User summary table**: pick columns with `--users_summary+`, the first one is used for sorting. Available columns are `opened PRs`, `merged PRs`, `commented PRs`, `opened issues`, `commented issues` and `all opened`:

  ```bash
  repostat analyze Borda/pyRepoStats --output_path ./stats --users_summary+ "merged PRs" --users_summary+ "opened issues"
  ```

  | user                                  | merged PRs | opened issues |
  | :------------------------------------ | ---------: | ------------: |
  | dependabot[bot]                       |         29 |             0 |
  | [Borda](https://github.com/Borda)     |         17 |             5 |
  | pre-commit-ci[bot]                    |         11 |             0 |
  | [Copilot](https://github.com/Copilot) |          4 |             0 |

- **Contribution filter**: `--min_contribution N` hides users below `N` in the printed table (using its first selected column) and in charts (using their timeline totals). CSV exports retain all users:

  ```bash
  repostat analyze Borda/pyRepoStats --output_path ./stats --min_contribution 10 --users_summary+ "merged PRs"
  ```

- **Time frame**: `--date_from` and `--date_to` limit created issues, merged PRs and comments/reviews:

  ```bash
  repostat analyze Borda/pyRepoStats --output_path ./stats --date_from "2023-01-01" --date_to "2023-12-31"
  ```

- **Contribution timeline**: `--user_comments+` takes a time granularity (`D` day, `W` week, `M` month, `Y` year) and optionally an item type (`issue`, `pr`, `all`):

  ```bash
  # weekly aggregation over issues and PRs
  repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W

  # weekly aggregation for issues and PRs separately
  repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W --user_comments+ issue --user_comments+ pr

  # weekly and monthly sampling
  repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W --user_comments+ M
  ```

  Each call draws a double chart: (a) cumulative aggregation over all users and (b) a heatmap with time on the Y-axis and users on the X-axis.

- **Figure format**: `--figure_format png` (or `svg`) changes the saved figure type, the default is `pdf`.

- **Options file**: `--config` reads the options of `analyze` from a YAML file, with the option names as keys. An option given after `--config` overrides the file, and one with a `+` adds to its list. For example, save this as `analyze.yaml`:

  ```yaml
  output_path: ./stats
  min_contribution: 1
  users_summary:
    - merged PRs
    - opened issues
  user_comments:
    - M
  figure_format: png
  ```

  ```bash
  repostat analyze Borda/pyRepoStats --config analyze.yaml
  ```

### Example output

An illustrative monthly timeline with sample contribution counts:

![User comments aggregated per month](./docs/images/user-comments-monthly.svg)

A weekly view of the same sample counts as PNG, and an older example from a larger project:

![User comments aggregated per week](./docs/images/user-comments-weekly.png)

![User-comments-aggregation](./docs/images/user-comments-aggregation.png)

## Output files

Everything lands in `--output_path`:

| File                                                          | Content                               |
| :------------------------------------------------------------ | :------------------------------------ |
| `dump-github_<owner>-<repo>.json`                             | the cache written by `scrape`         |
| `github_<owner>-<repo>_users-summary.csv`                     | per-user table                        |
| `github_<owner>-<repo>_user-comments_freq_<F>_type_<T>.csv`   | timeline table                        |
| `github_<owner>-<repo>_user-comments_freq_<F>_type_<T>.<ext>` | timeline figure (`pdf`, `png`, `svg`) |

## Environment variables

| Variable                   | Effect                                                                        |
| :------------------------- | :---------------------------------------------------------------------------- |
| `GH_API_TOKEN`             | GitHub token, takes priority over the variables below                         |
| `GITHUB_TOKEN`, `GH_TOKEN` | GitHub token, as used by GitHub Actions and `gh`                              |
| `SHOW_FIGURE`              | set `SHOW_FIGURE=0` to skip opening figure windows, e.g. on a server or in CI |

## Repo stats action

The repository also ships a GitHub Action that keeps one SVG with the stars, the Used by count and the PyPI downloads of a repository. Each run records the latest completed period (a day, a week or a month, in UTC) and draws the history. The SVG holds its own state, so the file is the whole database: the next run reads it back, and no other storage is needed.

The action installs nothing. It runs the standard-library code of this repository with the first `python3` on the `PATH` of a Linux runner, which must be Python 3.12 or newer, in isolated mode (`python3 -I -S`).

The shortest integration calls the [reusable workflow](#reusable-workflow). To own the steps yourself, start from [examples/repo-stats.yml](examples/repo-stats.yml): check out the branch, run the action, and commit the file when the `changed` output is `true`. Pin the action to a commit SHA in production.

Embed the file in a README with `![Repo stats](assets/repo-stats.svg)`, or through the raw URL of the file on the branch that holds it. A sample, drawn from made-up numbers:

![Sample repo stats](assets/repo-stats-sample.svg)

This repository runs the reusable workflow on itself ([caller](.github/workflows/repo-stats.yml)); each update arrives as a pull request:

![Repo stats of this repository](assets/repo-stats.svg)

### Reusable workflow

[publish-stats.yml](.github/workflows/publish-stats.yml) records the stats and keeps one pull request open with the newest SVG. Merge it whenever the default branch should catch up; later runs continue from the version that is not merged yet.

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
    uses: Borda/pyRepoStats/.github/workflows/publish-stats.yml@v0.2.0
    with:
      package: <PyPI project name> # optional
```

| Input     | Default                 | Meaning                                              |
| :-------- | :---------------------- | :--------------------------------------------------- |
| `package` | none                    | PyPI package whose downloads are recorded            |
| `title`   | none                    | title above the numbers                              |
| `output`  | `assets/repo-stats.svg` | path of the SVG in the repository                    |
| `branch`  | `repo-stats-update`     | branch of the pull request; the workflow rewrites it |

With the default token, the repository must allow GitHub Actions to create pull requests (Settings, Actions, General), and workflows do not run on the pull request. Pass `secrets: { token: ... }` with a personal access token or an app token when required checks have to run. The commit and the pull request come from [peter-evans/create-pull-request](https://github.com/peter-evans/create-pull-request). For other presentation inputs, use the action in your own workflow.

### Run it locally

The same code runs as a command of the installed package. It writes the SVG to `assets/repo-stats.svg` in the current folder, and `--output` names another file. The options have the names of the inputs below, except the token, which comes from `GITHUB_TOKEN`:

```bash
python -m repo_stats.metrics --repository Borda/pyRepoStats
```

### Inputs

All inputs of the action are optional.

| Input           | Default                 | Meaning                                                                                                                                                               |
| :-------------- | :---------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repository`    | `github.repository`     | repository to measure, as `owner/name`                                                                                                                                |
| `package`       | none                    | PyPI package whose downloads are recorded; without it the downloads are left out                                                                                      |
| `frequency`     | `week`                  | size of one period: `day`, `week` (Monday to Sunday) or `month`                                                                                                       |
| `periods`       | by frequency            | periods drawn, 1 to 200: 30 for `day`, 12 for `week` and `month`, or the history limit if smaller                                                                     |
| `history-limit` | by frequency            | periods kept in the file, 1 to 2000: 366 for `day`, 104 for `week`, 60 for `month`                                                                                    |
| `output`        | `assets/repo-stats.svg` | path of the SVG inside the workspace; an existing file there is the state the run continues                                                                           |
| `title`         | none                    | title above the numbers, up to 80 characters                                                                                                                          |
| `show`          | all three               | comma-separated subset of `stars`, `used_by`, `downloads`; the file always stores all of them                                                                         |
| `colors`        | built in                | JSON object of series colors, such as `{"stars": "#b8860b", "used_by": "purple"}`; a series left out keeps its color; each value is `#rgb`, `#rrggbb` or a color name |
| `background`    | none                    | background as `#rgb`, `#rrggbb` or a color name                                                                                                                       |
| `theme`         | `light`                 | `light`, `dark` or `auto`                                                                                                                                             |
| `token`         | `github.token`          | token for the REST reads of the repository; it is sent to the GitHub API only                                                                                         |
| `render-only`   | `false`                 | `true` draws the file again from its stored history with the new presentation inputs, fetching no metric                                                              |
| `reset`         | `false`                 | `true` discards the stored history when its identity conflicts with the inputs; a last resort                                                                         |

Outputs: `changed` (`true` when the content of the file changed) and `path` (the file, relative to the workspace).

### Schedule

A run records the latest completed period, so schedule it a few times inside the window before the next period closes: a later run in the same window refreshes the downloads and the Used by count of the recorded period. Times are UTC.

| `frequency` | cron                 | runs                                               |
| :---------- | :------------------- | :------------------------------------------------- |
| `day`       | `17 1,7,13,19 * * *` | four a day; a run after 01:00 records yesterday    |
| `week`      | `17 6 * * 1-4`       | Monday records the week, Tuesday to Thursday retry |
| `month`     | `17 6 1-4 * *`       | the first four days of the month                   |

A period in which no run succeeded is a gap, and the next recorded period starts its star count again.

### Publishing recipes

The action never pushes. It writes the file in the workspace, and the steps after it decide where the file goes. The example commits to the branch the workflow runs on; the recipes below change only the checkout and the commit steps. The caller owns branch protection, the bot identity, the token scope and the concurrency group.

**A branch of its own.** Use it when the default branch is protected, so a bot commit cannot land there. Create the branch once, then check it out instead of the default branch and keep the rest of the example. The workflow still runs from the default branch, because a scheduled workflow always does.

```bash
git switch --orphan repo-stats
git commit --allow-empty -m "docs: start repo stats"
git push origin repo-stats
```

```yaml
      - uses: actions/checkout@v7
        with:
          ref: repo-stats
      - id: stats
        uses: Borda/pyRepoStats@v0.2.0
        with:
          output: repo-stats.svg
```

Embed it through the raw URL of the file on that branch: `https://raw.githubusercontent.com/<owner>/<repo>/repo-stats/repo-stats.svg`.

**A pull request.** Call the [reusable workflow](#reusable-workflow).

**Two jobs.** Use it to keep the write token away from the step that fetches. The first job needs only `contents: read`, and the second job, which has `contents: write`, only copies the file and pushes it. The second job checks out the commit the first one started from, so the push fails instead of overwriting a branch that moved in between.

```yaml
jobs:
  generate:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    outputs:
      changed: ${{ steps.stats.outputs.changed }}
      path: ${{ steps.stats.outputs.path }}
      sha: ${{ steps.sha.outputs.sha }}
    steps:
      - uses: actions/checkout@v7
        with:
          ref: ${{ github.ref_name }}
          persist-credentials: false
      - id: sha
        run: echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
      - id: stats
        uses: Borda/pyRepoStats@v0.2.0
      - if: steps.stats.outputs.changed == 'true'
        uses: actions/upload-artifact@v7
        with:
          name: repo-stats
          path: ${{ steps.stats.outputs.path }}
  publish:
    needs: generate
    if: needs.generate.outputs.changed == 'true'
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v7
        with:
          ref: ${{ needs.generate.outputs.sha }}
      - uses: actions/download-artifact@v8
        with:
          name: repo-stats
          path: ${{ runner.temp }}/repo-stats
      - env:
          SVG: ${{ needs.generate.outputs.path }}
          BRANCH: ${{ github.ref_name }}
        run: |
          mkdir -p "$(dirname "$SVG")"
          cp "$RUNNER_TEMP/repo-stats/$(basename "$SVG")" "$SVG"
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git --literal-pathspecs add -- "$SVG"
          git commit -m "docs: update repo stats"
          git push origin "HEAD:refs/heads/$BRANCH"
```

### Good to know

- The file is the state: check out the branch that holds it before the run. A file in the earlier weekly-metrics layout (schema 1) is adopted without losing a period.
- A changed `frequency`, or a `package` that changes while downloads are recorded, stops the run and names writing to a new `output`. A file that cannot be read stops the run and is never overwritten.
- GitHub offers no API for the Used by count, so it is read from the dependents page of the repository. When that page cannot be read, a new period stores the count as missing and the run warns, while a rerun of a recorded period keeps the count it has; the same holds for downloads, and stars are still recorded.
- PyPI Stats leaves out days without downloads. Such a day counts as zero when a later day has a row; a day after the last row is not published yet, so a period that reaches past it has no total until a later run.
- `theme: auto` was checked in Chromium, where the image follows the light or dark theme of the page, on GitHub too. Other browsers were not checked and may ignore the page theme; pick `light` or `dark` when every reader must see the same image.
- The raw URL of a file in a private repository answers 404 to a reader without access, so embed it that way for public repositories only.
- The action installs nothing: it runs on the standard library of the `python3` of the runner (3.12 or newer), and its step takes about one second on a GitHub-hosted runner.
- GitHub can disable scheduled workflows of a repository without recent activity. Keep `workflow_dispatch` in the workflow and re-enable it on the Actions tab if it was disabled.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e . -r tests/requirements.txt
SHOW_FIGURE=0 pytest tests src
```

Linting and formatting are pinned in `.pre-commit-config.yaml`, run them with `pre-commit run --all-files`.

## Contribution

Any help or suggestions are welcome.

- **Questions and ideas**: use [Discussions](https://github.com/Borda/pyRepoStats/discussions), the Q&A category is the place for usage help.
- **Bugs and feature requests**: open an [issue](https://github.com/Borda/pyRepoStats/issues/new/choose).
