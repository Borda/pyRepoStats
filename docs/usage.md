# Usage

Use `--help` to see every option of each command:

```bash
repostat --help
repostat scrape --help
repostat analyze --help
repostat dependents --help
```

## User summary table

The table lists everyone who opened or commented on an issue or pull request. Pick columns with `--users_summary+`, the first one is used for sorting, and users with equal numbers are in name order. Available columns are `opened PRs`, `merged PRs`, `commented PRs`, `opened issues`, `commented issues` and `all opened`:

```bash
repostat analyze Borda/pyRepoStats --output_path ./stats --users_summary+ "merged PRs" --users_summary+ "opened issues"
```

| user                                  | merged PRs | opened issues |
| :------------------------------------ | ---------: | ------------: |
| dependabot[bot]                       |         29 |             0 |
| [Borda](https://github.com/Borda)     |         17 |             5 |
| pre-commit-ci[bot]                    |         11 |             0 |
| [Copilot](https://github.com/Copilot) |          4 |             0 |

## Contribution filter

`--min_contribution N` hides users below `N` in the printed table (using its first selected column) and in charts (using their timeline totals). CSV exports retain all users. When no user reaches `N`, the timeline figure is skipped:

```bash
repostat analyze Borda/pyRepoStats --output_path ./stats --min_contribution 10 --users_summary+ "merged PRs"
```

## Time frame

`--date_from` and `--date_to` limit issue and PR openings, PR merges, and comments and reviews. Both bounds are inclusive, and a date without a time means midnight UTC. A comment counts on the day it was posted, also when it was edited later. The example uses an explicit end time to include contributions on the final day.

```bash
repostat analyze Borda/pyRepoStats --output_path ./stats --date_from "2023-01-01" --date_to "2023-12-31T23:59:59Z" --users_summary+ "all opened"
```

## Contribution timeline

`--user_comments+` takes a time granularity (`D` day, `W` week, `M` month, `Y` year) and optionally an item type (`issue`, `pr`, `all`):

```bash
# weekly aggregation over issues and PRs
repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W

# weekly aggregation for issues and PRs separately
repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W --user_comments+ issue --user_comments+ pr

# weekly and monthly sampling
repostat analyze Borda/pyRepoStats --output_path ./stats --user_comments+ W --user_comments+ M
```

Each combination of granularity and item type gets its own double chart: (a) the contributions per period, stacked by user, and (b) a heatmap with time on the Y-axis and users on the X-axis. Both show only the users that reach [`--min_contribution`](#contribution-filter) in that timeline, which is 3 by default. When no user reaches it, only the CSV table is written; when no comment matches, neither file is written. A file that an earlier run saved under the name of one not written is deleted.

## Dependents

The `dependents` command lists the repositories that depend on a project, with their stars and forks. It joins two lists, the dependents page of GitHub and the public index [ecosyste.ms](https://ecosyste.ms), prints a table, the most starred first, and saves a CSV. The `source` column names the lists that have the entry: `GitHub`, `ecosyste.ms` or `GitHub + ecosyste.ms`. It needs no token and no `scrape`:

```bash
mkdir -p ./stats
repostat dependents Borda/pyRepoStats --output_path ./stats
```

- `--type package` lists the packages that depend on the project, by their repository, and `--type all` lists both, each in its own table and file.
- `--min_stars 10` hides the smaller ones in the printed table, by default it shows all; the CSV always keeps all.
- `--max_pages 30` reads only the first 30 pages of each type, source and package, by default all are read. A GitHub page holds up to 30 entries and takes about three seconds, so a project with 30,000 dependents needs an hour or more. GitHub limits the requests now and then; the run then waits and tries the page again, for up to eight minutes. When you stop a run with Ctrl+C, or a later page cannot be read, the entries read so far are saved to a file that ends with `_partial.csv`. A run that is killed saves nothing.

### Search public code

`--code_search true` adds a third source: it searches the public code on GitHub for files that require the Python packages of the project. This finds repositories that neither list has, and their `source` includes `code search`:

```bash
repostat dependents Borda/pyRepoStats --output_path ./stats --code_search true
```

- It needs a GitHub token, which `repostat` [finds on its own](authentication.md) after `gh auth login` or in the environment; this command has no `--auth_token`. A token that GitHub refuses ends the run at the start. It finds repositories, not packages, so `--type package` refuses it, and with `--type all` it adds to the repositories only.
- GitHub allows ten searches in a minute and shows 100 files for each, so a package in 9,000 files takes about 15 minutes. `--max_pages 20` stops after 20 result pages for each package.
- The names of the packages come from ecosyste.ms, for PyPI and conda. The run prints them at the start, because anyone can name your repository as the source of a package. Without a name there, the run ends at once.
- It reads `requirements*.txt` and text files in a `requirements` folder, `pyproject.toml`, `setup.py`, `setup.cfg`, `environment*.yml` or `.yaml`, and `Pipfile`. `Pipfile.lock`, `uv.lock` and `poetry.lock` are left out, because they also hold packages that the project does not require itself. A `requirements.txt` with all installed packages, as `pip freeze` writes it, does count.
- Only a line that requires the package counts, not a comment or a longer name. The search shows a few lines around a match, so now and then a list with another purpose is taken for requirements.
- GitHub shows at most 1,000 results of one search, so the run splits a larger one by file size. More than 1,000 files of the same size cannot be split, and the run then prints a warning.
- GitHub does not search all code: forks, files of 384 KB or more, and repositories without activity in the last year are missing.
- Private repositories that your token can read are left out.
- When a request fails, the run waits and tries it again three times. After that, it ends like a stopped run: all entries read so far, from all sources, are saved to the `_partial.csv` file, and the table of an earlier complete run stays.

### What to know about the numbers

- GitHub does not sort the list by stars. When `--max_pages` ends the run early, the most starred ones may be missing. The run then says that GitHub lists more.
- The totals on the GitHub page can be much higher than the number of entries that its pages list, and the run then prints a warning with both numbers. GitHub calls the totals approximate, and the command can only save what one of the two sources lists.
- GitHub does not list repositories without a dependency graph. Since June 2025 the graph is [off by default in new public repositories](https://github.blog/changelog/2025-06-17-dependency-graph-now-defaults-to-off/), and GitHub turns it off in inactive ones, so many real dependents are missing there. The second source fills a part of this gap.
- ecosyste.ms finds the packages by the source repository that they state, and the run prints their names. Its entries can be older: some repositories are renamed or deleted by now, and stars and forks may be out of date. For an entry in both lists, the numbers of GitHub are saved.
- The run sends the name of the project to ecosyste.ms. If it cannot be read, the run prints a warning and saves the list of GitHub alone. Its data is under the CC BY-SA 4.0 license, which asks you to name the source when you publish it.
- A repository that publishes several dependent packages is saved once.
- GitHub offers no API for its list. If a GitHub page cannot be read, also after five more attempts, or its layout has changed, the run ends with an error and the CSV of an earlier complete run stays. When there are no dependents, that CSV is deleted.
- When a repository publishes several packages, GitHub shows only the dependents of the first one; ecosyste.ms adds those of the others.
- Packages without a link to a repository on GitHub are left out; GitHub lists them under the user `ghost`.
- The `robots.txt` of GitHub asks crawlers to stay away from these pages, so run the command rarely, and set `--max_pages` for a project with many dependents.

## Figure format

`--figure_format png` (or `svg`) changes the saved figure type, the default is `pdf`.

## Options file

`--config` reads the options of `analyze` from a YAML file, with the option names as keys. An option given after `--config` overrides the file, and one with a `+` adds to its list. For example, save this as `analyze.yaml`:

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

## Example output

An illustrative monthly timeline with sample contribution counts:

![User comments aggregated per month](images/user-comments-monthly.svg)

A weekly view of the same sample counts as PNG, and an older example from a larger project:

![User comments aggregated per week](images/user-comments-weekly.png)

![User-comments-aggregation](images/user-comments-aggregation.png)
