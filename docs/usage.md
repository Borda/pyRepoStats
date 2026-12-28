# Usage

Use `--help` to see every option of each command:

```bash
repostat --help
repostat scrape --help
repostat analyze --help
```

## User summary table

The table lists everyone who opened or commented on an issue or pull request. Pick columns with `--users_summary+`, the first one is used for sorting. Available columns are `opened PRs`, `merged PRs`, `commented PRs`, `opened issues`, `commented issues` and `all opened`:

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

Each call draws a double chart: (a) cumulative aggregation over all users and (b) a heatmap with time on the Y-axis and users on the X-axis.

## Dependents

`fetch_repo_dependents` reads the dependents page of GitHub and stores the name, stars and forks of every repository or package that depends on the project. It needs no token. `--dependent_type` is `repository` (default), `package` or `all`:

```bash
repostat fetch_repo_dependents Borda/pyRepoStats --output_path ./stats --dependent_type all
```

Once the repository is scraped too, `--dependents` of `analyze` prints them and saves a CSV, and `--min_stars` hides the smaller ones:

```bash
repostat analyze Borda/pyRepoStats --output_path ./stats --dependents repository --min_stars 10
```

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
