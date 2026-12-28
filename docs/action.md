# Repo stats action

The GitHub Action `Borda/pyRepoStats` keeps one SVG with the stars, the Used by count and the PyPI downloads of a repository. Each run records the latest completed period (a day, a week or a month, in UTC) and draws the history. The SVG holds its own state, so the file is the whole database: the next run reads it back, and no other storage is needed.

A sample, drawn from made-up numbers:

![Sample repo stats](images/repo-stats-sample.svg)

The live file of this project, which its own [workflow](https://github.com/Borda/pyRepoStats/blob/main/.github/workflows/repo-stats.yml) keeps on [a separate branch](action-publishing.md#a-branch-of-its-own):

![Repo stats of this repository](https://raw.githubusercontent.com/Borda/pyRepoStats/repo-stats/repo-stats.svg)

## Quick start

There are two ways to run it:

- Call the [reusable workflow](action-publishing.md#reusable-workflow). It is the shortest way and opens a pull request with each update.
- Own the steps yourself, starting from [examples/repo-stats.yml](https://github.com/Borda/pyRepoStats/blob/main/examples/repo-stats.yml): check out the branch, run the action, and commit the file when the `changed` output is `true`. [Publishing](action-publishing.md) has the schedule and more recipes.

Then embed the file in your README with `![Repo stats](assets/repo-stats.svg)`, or through the raw URL of the file on the branch that holds it.

The action installs nothing. It runs the standard-library code of this repository with the first `python3` on the `PATH` of a Linux runner, which must be Python 3.12 or newer, in isolated mode (`python3 -I -S`). Its step takes about one second on a GitHub-hosted runner. Pin the action to a commit SHA in production.

## Inputs

All inputs of the action are optional.

| Input           | Default                 | Meaning                                                                                                                                                          |
| :-------------- | :---------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repository`    | `github.repository`     | repository to measure, as `owner/name`                                                                                                                           |
| `package`       | none                    | PyPI package whose downloads are recorded; without it no downloads are recorded, and the image shows a dash for them                                             |
| `frequency`     | `week`                  | size of one period: `day`, `week` (Monday to Sunday) or `month`                                                                                                  |
| `periods`       | by frequency            | periods drawn, 1 to 200: 30 for `day`, 12 for `week` and `month`, or the history limit if smaller                                                                |
| `history-limit` | by frequency            | periods kept in the file, 1 to 2000: 366 for `day`, 104 for `week`, 60 for `month`; see [History limit](#history-limit)                                          |
| `output`        | `assets/repo-stats.svg` | path of the SVG inside the workspace; an existing file there is the state the run continues                                                                      |
| `title`         | repository and period   | title above the numbers, up to 80 characters; the default reads like `owner/name weekly growth`                                                                  |
| `show`          | all three               | comma-separated subset of `stars`, `used_by`, `downloads`; the file always stores all of them; leave `downloads` out when you have no package                    |
| `colors`        | built in                | JSON object of series colors, such as `{"stars": "#b8860b", "used_by": "purple"}`; a series left out keeps its color; each value is a [color](#colors-and-theme) |
| `background`    | none                    | background [color](#colors-and-theme)                                                                                                                            |
| `theme`         | `light`                 | `light`, `dark` or `auto`; a solid `background` replaces it, see [Colors and theme](#colors-and-theme)                                                           |
| `token`         | `github.token`          | token for the REST reads of the repository; it is sent to the GitHub API only                                                                                    |
| `render-only`   | `false`                 | `true` draws the file again from its stored history with the new presentation inputs, fetching no metric                                                         |
| `reset`         | `false`                 | `true` discards the stored history when its identity conflicts with the inputs; a last resort                                                                    |

## Outputs

| Output    | Meaning                                                                                                                                 |
| :-------- | :-------------------------------------------------------------------------------------------------------------------------------------- |
| `changed` | `true` when the run wrote new content; `false` when the result matched the file byte for byte, and the file was then not written at all |
| `path`    | the file, relative to the workspace                                                                                                     |
| `week`    | ISO year and week in which the latest recorded period ended, such as `2026/46`; a `render-only` run reads it from the file too          |

## What the numbers mean

- **Stars** are the count at the first successful run after a period ended. Later runs in the same window keep it.
- **Used by** is the count at the latest successful run in that window, so it can be a few days younger than the stars.
- **New stars** and **New used by** in the chart are differences between two recorded counts. They show the change between two runs, not the exact number of events between the first and the last day of a period.
- **Downloads** are the sum of the daily PyPI Stats rows of the period, without mirrors, so they do match its dates.

A period in which no run succeeded is a gap, and the next recorded period starts its star count again.

## History limit

`history-limit` is applied when a run adds a new period. A lower limit therefore does not shorten the file when the latest period is already recorded, or with `render-only`; the next new period does. A run that adopts a schema 1 file keeps every period once, and the limit applies from the next new period on.

## Colors and theme

A color is `#rgb`, `#rrggbb` or one of these names: `black`, `white`, `gray`, `grey`, `silver`, `red`, `crimson`, `orange`, `gold`, `goldenrod`, `yellow`, `green`, `teal`, `cyan`, `blue`, `navy`, `purple`, `magenta`, `pink`, `brown`. `background` also takes `transparent`. Other CSS names, such as `rebeccapurple`, are refused.

With a solid `background`, the text and grid colors follow that background and `theme` has no effect, `auto` included. The default theme is `light`. When the image should follow the theme of the reader, set `theme: auto` and leave `background` out or set it to `transparent`.

## Run it locally

The same code runs as a command of the installed package. It writes the SVG to `assets/repo-stats.svg` in the current folder, and `--output` names another file. The options have the names of the inputs above, except the token, which comes from `GITHUB_TOKEN`:

```bash
python -m repo_stats.metrics --repository Borda/pyRepoStats
```

## Good to know

- The file is the state: check out the branch that holds it before the run. A file in the earlier weekly-metrics layout (schema 1) can be [adopted](upgrading.md#repo-stats-svg-with-schema-1).
- A changed `frequency`, or a `package` that changes while downloads are recorded, stops the run and names writing to a new `output`. A file that cannot be read stops the run and is never overwritten.
- GitHub offers no API for the Used by count, so it is read from the dependents page of the repository. When that page cannot be read, a new period stores the count as missing and the run warns, while a rerun of a recorded period keeps the count it has; the same holds for downloads, and stars are still recorded.
- PyPI Stats leaves out days without downloads. Such a day counts as zero when it lies between the first and the last row of the response. A day after the last row is not published yet, so a period that reaches past it has no total until a later run. A new period that begins before the first row gets no total either, because the response does not cover all of its days.
- `theme: auto` was checked in Chromium, where the image follows the light or dark theme of the page, on GitHub too. Other browsers were not checked and may ignore the page theme; pick `light` or `dark` when every reader must see the same image.
- The raw URL of a file in a private repository answers 404 to a reader without access, so embed it that way for public repositories only.
- GitHub can disable scheduled workflows of a repository without recent activity. Keep `workflow_dispatch` in the workflow and re-enable it on the Actions tab if it was disabled.
