# Upgrading from v0.1.7

v0.2.0 changed the command line, the import name and the supported Python versions. The [changelog](https://github.com/Borda/pyRepoStats/blob/main/CHANGELOG.md) lists every change; this page shows what to type instead.

## Before you upgrade

You need Python 3.12 or newer. pip installs the packages below; raise any older pin first:

| Package                    | Minimum |
| :------------------------- | :------ |
| `numpy`                    | 2.0     |
| `pandas`                   | 2.2.2   |
| `matplotlib`               | 3.9     |
| `PyGithub`                 | 2.10.0  |
| `requests`                 | 2.32    |
| `jsonargparse[signatures]` | 4.40    |
| `tabulate`                 | 0.9     |
| `tqdm`                     | 4.66    |
| `packaging`                | 22      |

If you cannot move yet, stay on v0.1.7. It needs Python 3.11 or older and pandas below 3:

```bash
pip install "pandas<3" https://github.com/Borda/pyRepoStats/archive/v0.1.7.zip
```

The same command in a separate environment is also the way back after an upgrade. The repo stats action is a separate tool: it needs only Python 3.12 on the runner and none of these packages.

## Commands

The single command is now two. `scrape` downloads, `analyze` reports from the cache.

| v0.1.7                                         | Now                                                              |
| :--------------------------------------------- | :--------------------------------------------------------------- |
| `repostat -gh owner/name -o ./stats`           | `repostat scrape owner/name --output_path ./stats`               |
| `python -m repostats.cli -gh owner/name …`     | `python -m repo_stats scrape owner/name …`                       |
| `-t <token>`                                   | `--auth_token <token>`, or [no token](authentication.md)         |
| `-o ./stats`                                   | `--output_path ./stats`                                          |
| `-n 5`                                         | `--min_contribution 5`                                           |
| `--offline`                                    | nothing, `analyze` is offline by default                         |
| no `--offline` with a report                   | `--offline false`, or run `scrape` first                         |
| `--users_summary "merged PRs" "opened issues"` | `--users_summary+ "merged PRs" --users_summary+ "opened issues"` |
| `--user_comments W M issue`                    | `--user_comments+ W --user_comments+ M --user_comments+ issue`   |

For example, this call of v0.1.7 downloads and reports in one step:

```bash
repostat -gh owner/name -o ./stats -n 5 --users_summary "merged PRs" "opened issues" --user_comments W
```

It becomes the lines below. The output folder must exist, because neither command creates it:

```bash
mkdir -p ./stats
repostat scrape owner/name --output_path ./stats
repostat analyze owner/name --output_path ./stats --min_contribution 5 --users_summary+ "merged PRs" --users_summary+ "opened issues" --user_comments+ W
```

In Python code, replace `import repostats` with `import repo_stats`. The modules `host` and `github` are now the package `repo_stats.hosts`, so write `from repo_stats.hosts import GitHub`. The two report methods of `Host` are functions in `repo_stats.report`.

## Cache and output files

- An old cache still loads. Pass its folder as `--output_path`, because the default folder moved with the package.
- v0.1.7 stored at most 30 comments per issue or pull request. An item keeps that short list until it changes on GitHub, so scrape into an empty folder once if you need full counts.
- Timeline files are named `…_freq_W_type_all.csv` instead of `…_freq:W_type:all.csv`. Update scripts that read them.

## Repo stats SVG with schema 1

This concerns only an SVG from the earlier weekly metrics script. The action adopts such a file when it finds it at `output`:

1. Keep a copy of the file. The action rewrites it in the new layout, and the copy is the only way back.
1. Set `frequency: week`, which is the default, and set `package` to the package the file was recorded for. Any other value stops the run and leaves the file as it is.
1. Run the action. Every period keeps its dates and stars. The Used by counts stay too, with one exception: when the file already holds the latest completed week, that week gets the count that this run reads. Downloads are calculated again for each period that PyPI Stats still covers, so those numbers can change; older ones stay.
1. Check the result before you delete the copy. The [history limit](action.md#history-limit) is not applied in this run, but it is from the next new period on, and drops the oldest periods above it. Raise `history-limit` first if you want to keep them.
