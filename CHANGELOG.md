# Changelog

All notable changes to this project are documented in this file.

## [v0.3.0] — 2026-12-31

### 🚀 Added

- `repostat dependents` lists the repositories or packages that depend on a project, with their stars and forks, as a table and a CSV. It joins the lists of GitHub and ecosyste.ms. ([#107](https://github.com/Borda/pyRepoStats/pull/107))
- `repostat dependents --code_search true` also searches the public code on GitHub for repositories that require the Python packages of the project. ([#108](https://github.com/Borda/pyRepoStats/pull/108))

### ⚠️ Breaking Changes

- Python imports only, the command line is unchanged: `repo_stats.host` and `repo_stats.github` are now the package `repo_stats.hosts`, which exports `Host` and `GitHub`. The methods `Host.print_users_summary` and `Host.show_user_comments` are functions of `repo_stats.report` that take the host as first argument, and the file name templates `CSV_USERS_SUMMARY`, `CSV_USER_COMMENTS` and `PDF_USER_COMMENTS` moved there with them. ([#100](https://github.com/Borda/pyRepoStats/pull/100))

### 🔧 Fixed

- `analyze` deletes the user summary of an earlier run when the repository has no issues or pull requests, so an old table no longer passes for a current one. ([#106](https://github.com/Borda/pyRepoStats/pull/106))
- On Windows, a failed save over a read-only cache no longer leaves a temporary file behind. ([#106](https://github.com/Borda/pyRepoStats/pull/106))

## [v0.2.1] — 2026-12-29

### 🌱 Changed

- Minimum `pandas` raised from 2.0 to 2.2.2. ([#99](https://github.com/Borda/pyRepoStats/pull/99))
- Stated minimums for `tabulate` 0.9, `matplotlib` 3.9, `tqdm` 4.66 and `packaging` 22. ([#99](https://github.com/Borda/pyRepoStats/pull/99))
- Stated minimum for `jsonargparse[signatures]`: 4.40. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- `requests` is now a declared requirement, with minimum 2.32. It was already installed through `PyGithub`. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- The README is a short overview. The guide to the repo stats action moved to the documentation site, next to a new page on upgrading from v0.1.7. The input descriptions of the action now state the default title, what a missing package shows, when `history-limit` applies, and that a solid `background` replaces `theme`. ([#96](https://github.com/Borda/pyRepoStats/pull/96))
- The commit and the pull request of `publish-stats.yml` name the recorded ISO week, such as `docs: update repo stats 2026/52`. The action reports that week in a new output, `week`. ([#101](https://github.com/Borda/pyRepoStats/pull/101), [#104](https://github.com/Borda/pyRepoStats/pull/104))
- The exported user summary includes people who only commented, not only those who opened an issue or pull request. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- The user summary export sorts users with equal numbers by name. ([#103](https://github.com/Borda/pyRepoStats/pull/103))
- The `simple_tickets` entries of the cache no longer hold `count_at`. In `comments_timeline`, `count_at` is now the posting date instead of the last edit, and `comment_idx` is new. Newly fetched comments carry their ID, and items that failed to load are marked with `fetch_failed`. ([#97](https://github.com/Borda/pyRepoStats/pull/97), [#98](https://github.com/Borda/pyRepoStats/pull/98), [#103](https://github.com/Borda/pyRepoStats/pull/103))
- `scrape` waits for the hourly GitHub request limit only when it resets within 60 seconds. If the limit resets later and is reached while item details are fetched, the run ends and saves the finished items; during the first issue and pull request listing the run exits without saving new progress. Keep the `--output_path` folder between runs to continue. A very large repository may need several runs. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- `publish-stats.yml` stops with an error when the update branch has an open pull request into another branch, because the run would mix the two histories. Set another `branch` for each branch you run on. ([#99](https://github.com/Borda/pyRepoStats/pull/99))

### 🔧 Fixed

- `analyze` without a cache names the command to run instead of ending in `KeyError: 'raw_tickets'`. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- `analyze` works on a repository that has only issues or only pull requests. The columns of the missing type hold zeros, and a timeline without events is skipped with a warning. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- When no user reaches `--min_contribution`, the timeline CSV is still saved and the figure is skipped with a warning. Before, the run stopped with an error. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- A comment counts on the day it was posted. Before, an edit could move it into or out of the `--date_from` / `--date_to` window. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- Issues of a repository with `pull` in its name are no longer counted as pull requests. ([#97](https://github.com/Borda/pyRepoStats/pull/97))
- `scrape` saves the finished items when a request for item details times out or fails, and the next run fetches only the unfinished ones. One failed item no longer stops the others. After three connection or server failures in a row the run stops and saves what it has. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- An interruption while the cache is saved no longer leaves a broken file; the old cache stays in place. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- `publish-stats.yml` ignores an update branch that is left over from a merged or closed pull request, so it no longer brings back old numbers. ([#99](https://github.com/Borda/pyRepoStats/pull/99))
- `publish-stats.yml` accepts other spellings of `output`, such as `assets//repo-stats.svg`, without losing the history that waits in the pull request. ([#99](https://github.com/Borda/pyRepoStats/pull/99))
- When no update is pending, `publish-stats.yml` continues from the newest file on the branch it runs on, not from the commit that started the run, so a late or repeated run no longer drops history that was merged in the meantime. ([#104](https://github.com/Borda/pyRepoStats/pull/104))
- `publish-stats.yml` reads `output` as a file name, not as a Git pattern, so a name such as `:stats.svg` no longer stages another file. It now refuses a path with a comma, a newline or trailing white space. ([#104](https://github.com/Borda/pyRepoStats/pull/104))
- Two comments by one user on one issue or pull request in the same second are counted as two. Some comments cached by an older version count this way only after their item is fetched again. ([#103](https://github.com/Borda/pyRepoStats/pull/103))
- When a run has too little data to write a user comment table or figure, `analyze` deletes the one an earlier run saved under the same name, so an old report no longer passes for a current one. ([#103](https://github.com/Borda/pyRepoStats/pull/103))
- The documentation is corrected on what the user comment charts show and on how PyPI days without a download row are counted. ([#104](https://github.com/Borda/pyRepoStats/pull/104))

### 🔒 Security

- `--print_config` shows `**********` instead of the value of `--auth_token`. ([#98](https://github.com/Borda/pyRepoStats/pull/98))
- A fix for a medium-severity problem; details withheld, report privately. ([#102](https://github.com/Borda/pyRepoStats/pull/102))

## [v0.2.0] — 2026-12-28

### 🚀 Added

- GitHub Action `Borda/pyRepoStats` that records stars, the Used by count and PyPI downloads per completed day, week or month in one SVG that holds its own history. Series colors come from one JSON input, `colors`. The same code runs as `python -m repo_stats.metrics` on the standard library only. The README has publishing recipes, and `examples/repo-stats.yml` is a full workflow. ([#87](https://github.com/Borda/pyRepoStats/pull/87), [#88](https://github.com/Borda/pyRepoStats/pull/88), [#89](https://github.com/Borda/pyRepoStats/pull/89), [#90](https://github.com/Borda/pyRepoStats/pull/90))
- Reusable workflow `publish-stats.yml` that records the stats and keeps one pull request open with the newest SVG. Inputs: `package`, `title`, `output`, `branch`; optional secret: `token`. ([#92](https://github.com/Borda/pyRepoStats/pull/92))
- `repostat` finds a token on its own: after `--auth_token` and `GH_API_TOKEN` it tries `GITHUB_TOKEN`, `GH_TOKEN`, then the `gh auth login` session. `analyze --figure_format` saves figures as `png` or `svg` as well as `pdf` (default `pdf`). ([#84](https://github.com/Borda/pyRepoStats/pull/84))
- Options can come from a YAML file: `repostat analyze --config cfg.yaml owner/name`. Uses the new runtime dependency `jsonargparse[signatures]`. ([#43](https://github.com/Borda/pyRepoStats/pull/43))
- New runtime dependency `PyGithub >= 2.10.0`, which replaces `requests`. ([#44](https://github.com/Borda/pyRepoStats/pull/44), [#59](https://github.com/Borda/pyRepoStats/pull/59), [#75](https://github.com/Borda/pyRepoStats/pull/75))
- Documentation site built with MkDocs Material from `docs/`, published to GitHub Pages. ([#85](https://github.com/Borda/pyRepoStats/pull/85))

### ⚠️ Breaking Changes

- The import package is renamed from `repostats` to `repo_stats`. `import repostats` and `python -m repostats.cli` no longer work; use `repo_stats` and `python -m repo_stats`. The distribution name `repo-stats` and the console command `repostat` are unchanged. ([#19](https://github.com/Borda/pyRepoStats/pull/19))
- The flat command `repostat -gh owner/name ...` is replaced by `repostat scrape owner/name` (download) and `repostat analyze owner/name` (results). The short options `-t`, `-o`, `-n` are gone (use `--auth_token`, `--output_path`, `--min_contribution`), `analyze` is offline by default (`--offline true|false`), and list options are repeated with `+`, for example `--users_summary+ "merged PRs" --users_summary+ "opened issues"`. ([#43](https://github.com/Borda/pyRepoStats/pull/43))
- Timeline output files are renamed: `..._user-comments_freq:W_type:all.csv` and `.pdf` become `..._user-comments_freq_W_type_all.csv` and `.pdf`. ([#42](https://github.com/Borda/pyRepoStats/pull/42))
- Without `--output_path`, results and cache of a clone go to the folder that holds the installed package instead of the repository root: `src/` after `pip install -e .`, `site-packages` after `pip install .`. An old cache in the root is not found; pass its folder as `--output_path`. ([#19](https://github.com/Borda/pyRepoStats/pull/19))
- Python 3.12 or newer is required, and installing goes through pip only: `python setup.py install` and `pip install -r requirements.txt` no longer work because both files are gone. ([#83](https://github.com/Borda/pyRepoStats/pull/83), [#18](https://github.com/Borda/pyRepoStats/pull/18), [#32](https://github.com/Borda/pyRepoStats/pull/32))
- Minimum `numpy` raised from 1.14 to 2.0. ([#83](https://github.com/Borda/pyRepoStats/pull/83))
- First minimum for `pandas`: 2.0 (unbounded before). ([#55](https://github.com/Borda/pyRepoStats/pull/55))

### 🌱 Changed

- GitHub access goes through PyGithub. Issue and pull request details are fetched one at a time instead of by 7 parallel workers, with more requests per item. At the hourly limit the run usually waits for the reset instead of stopping. The cache keeps fewer fields. Old caches still load. ([#44](https://github.com/Borda/pyRepoStats/pull/44))
- Timeline charts use the `turbo` palette instead of `gist_ncar`. ([#84](https://github.com/Borda/pyRepoStats/pull/84))
- Importing the package no longer imports pandas or sets `display.max_columns`; `analyze` sets the option when it runs. ([#87](https://github.com/Borda/pyRepoStats/pull/87))

### 🔧 Fixed

- A token in `GH_API_TOKEN` is now used for requests. In v0.1.7 the variable was read but requests went out without it. ([#48](https://github.com/Borda/pyRepoStats/pull/48))
- The tool works with pandas 3. In v0.1.7 the analysis stops with an error there. ([#55](https://github.com/Borda/pyRepoStats/pull/55))
- The command starts on Python 3.12, where `distutils` no longer exists. Uses the new runtime dependency `packaging`. ([#83](https://github.com/Borda/pyRepoStats/pull/83))
- All comments of an issue or pull request are read, not only the first 30, and comments whose author account is gone no longer stop the run. Tickets cached by v0.1.7 keep their short comment list until they change on GitHub, so a fresh scrape is needed for full counts. ([#44](https://github.com/Borda/pyRepoStats/pull/44))
- An invalid `--date_from` or `--date_to` gives a warning and is ignored. In v0.1.7 it stopped the run with pandas 2 or newer. (ef2283b)
- Updates no longer store the review comments of a pull request in the cache again, so the file stops growing. (390dcec)
- The README names the right variable for hiding figures, `SHOW_FIGURE`. ([#84](https://github.com/Borda/pyRepoStats/pull/84))

## [v0.1.x] — 2020-11-08 to 2021-05-04

Versions v0.1.0 to v0.1.7. The version in front of an entry is the one that brought the change.

### 🚀 Added

- _v0.1.0:_ Command `repostat` that downloads the issues, pull requests and comments of a GitHub repository. A local cache keeps the data, so later runs fetch only what changed, and `--offline` skips the download.
- _v0.1.0:_ `--users_summary` prints a table of merged and commented pull requests and opened and commented issues per user, and saves it as CSV.
- _v0.1.0:_ `--user_comments` draws a timeline of comments per user by day, week, month or year, and saves it as CSV and PDF. ([#3](https://github.com/Borda/pyRepoStats/pull/3))
- _v0.1.0:_ A GitHub token from `--auth_token` or the variable `AUTH_TOKEN` raises the request limit.
- _v0.1.1:_ `--min_contribution` (`-n`) sets the minimum number of contributions for a user to appear in tables and figures. It was fixed at 3, which stays the default. (2371b74)
- _v0.1.1:_ `--user_comments` takes several values, which combine periods (`D`, `W`, `M`, `Y`) with item types (`issue`, `pr`, `all`). (d94d5b9)
- _v0.1.2:_ The cache also stores general information about the repository, and its host and name. (b8e625d)
- _v0.1.2:_ The title of the timeline figure shows when the data was last updated. (a55c238)
- _v0.1.4:_ Review comments on pull requests count as contributions. Caches from older versions lack them, so the tool warns and recommends a fresh download. (a787a52)
- _v0.1.5:_ `--date_from` and `--date_to` limit the reports to a time period. They apply to opened issues, merged pull requests, and comments. ([#6](https://github.com/Borda/pyRepoStats/pull/6))

### ⚠️ Breaking Changes

- _v0.1.2:_ The token variable is renamed from `AUTH_TOKEN` to `GH_API_TOKEN`. The new variable is read, but requests go out without the token until v0.2.0, so pass `--auth_token` in v0.1.2 to v0.1.7. (7040677)
- _v0.1.2:_ The cache uses new keys, so data from v0.1.1 and older is not reused and has to be downloaded again. (b8e625d)

### 🌱 Changed

- _v0.1.1:_ The size of the timeline figure adapts to the number of users and periods. (2371b74)
- _v0.1.1:_ Timeline files for all item types end in `type:all` instead of an empty type. (d94d5b9)
- _v0.1.3:_ Comments of the `stale` bot are ignored. (541d64e)
- _v0.1.7:_ Short comments with no real content, such as "LGTM", "Thanks" or "Great work", no longer count as contributions. A comment is skipped when such phrases make up at least 20% of its text. ([#8](https://github.com/Borda/pyRepoStats/pull/8))
- _v0.1.7:_ The Python method `Host.show_users_summary` is renamed to `print_users_summary`. The command line is unchanged. ([#8](https://github.com/Borda/pyRepoStats/pull/8))

### 🔧 Fixed

- _v0.1.2:_ Saved timeline figures include the complete legend. (a55c238)
- _v0.1.3:_ A GitHub request without an answer ends after a timeout instead of blocking the run: 5 seconds, and 15 seconds since v0.1.4. (541d64e, a787a52)
- _v0.1.6:_ Fetching the list of issues and pull requests no longer loops forever when the repository has no item with number 1. (dab5ca0)
- _v0.1.6:_ `--output_path` expands `~`, and the error for a missing folder names the folder. (fd7c7a0)
