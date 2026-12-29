# Publishing the repo stats

How to run the [repo stats action](action.md) on a schedule and where to put the file it writes.

## Reusable workflow

[publish-stats.yml](https://github.com/Borda/pyRepoStats/blob/main/.github/workflows/publish-stats.yml) records the stats and keeps one pull request open with the newest SVG. Merge it whenever the default branch should catch up; later runs continue from the version in the open pull request. Once that pull request is merged or closed, they continue from the file on the branch the workflow runs on. To run the workflow on several branches, give each its own `branch` input: a run stops with an error when the update branch has an open pull request into another branch. Merge the open pull request before you change `branch`: a run with the new name does not see the periods that wait in the old one. The commit and the pull request name the recorded ISO week, such as `docs: update repo stats 2026/52`.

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
    uses: Borda/pyRepoStats/.github/workflows/publish-stats.yml@v0.2.1
    with:
      package: <PyPI project name> # optional
```

| Input     | Default                 | Meaning                                                                               |
| :-------- | :---------------------- | :------------------------------------------------------------------------------------ |
| `package` | none                    | PyPI package whose downloads are recorded                                             |
| `title`   | repository and period   | title above the numbers                                                               |
| `output`  | `assets/repo-stats.svg` | path of the SVG in the repository, without a comma, a newline or trailing white space |
| `branch`  | `repo-stats-update`     | branch of the pull request; the workflow rewrites it                                  |

With the default token, the repository must allow GitHub Actions to create pull requests (Settings, Actions, General), and workflows do not run on the pull request. Pass `secrets: { token: ... }` with a personal access token or an app token when required checks have to run. The commit and the pull request come from [peter-evans/create-pull-request](https://github.com/peter-evans/create-pull-request). For the other [inputs](action.md#inputs), use the action in your own workflow.

## Schedule

A run records the latest completed period, so schedule it a few times inside the window before the next period closes: a later run in the same window refreshes the downloads and the Used by count of the recorded period. Times are UTC.

| `frequency` | cron                 | runs                                               |
| :---------- | :------------------- | :------------------------------------------------- |
| `day`       | `17 1,7,13,19 * * *` | four a day; a run after 01:00 records yesterday    |
| `week`      | `17 6 * * 1-4`       | Monday records the week, Tuesday to Thursday retry |
| `month`     | `17 6 1-4 * *`       | the first four days of the month                   |

## Publish from your own workflow

The action never pushes. It writes the file in the workspace, and the steps after it decide where the file goes. The [example](https://github.com/Borda/pyRepoStats/blob/main/examples/repo-stats.yml) commits to the branch the workflow runs on; the recipes below change only the checkout and the commit steps. For a pull request, call the [reusable workflow](#reusable-workflow) instead. The caller owns branch protection, the bot identity, the token scope and the concurrency group.

### A branch of its own

Use it when the default branch is protected, so a bot commit cannot land there. Create the branch once, then check it out instead of the default branch and keep the rest of the example. The workflow still runs from the default branch, because a scheduled workflow always does.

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
        uses: Borda/pyRepoStats@v0.2.1
        with:
          output: repo-stats.svg
```

Embed it through the raw URL of the file on that branch: `https://raw.githubusercontent.com/<owner>/<repo>/repo-stats/repo-stats.svg`.

### Two jobs

Use it to keep the write token away from the step that fetches. The first job needs only `contents: read`, and the second job, which has `contents: write`, only copies the file and pushes it. The second job checks out the branch and stops when it moved since the first job started, instead of overwriting the newer commits. Set the path of the SVG once, in the workflow-level `env`; both jobs read it from there.

```yaml
env:
  SVG: assets/repo-stats.svg

jobs:
  generate:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    outputs:
      changed: ${{ steps.stats.outputs.changed }}
      sha: ${{ steps.sha.outputs.sha }}
    steps:
      - uses: actions/checkout@v7
        with:
          ref: ${{ github.ref_name }}
          persist-credentials: false
      - id: sha
        run: echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
      - id: stats
        uses: Borda/pyRepoStats@v0.2.1
        with:
          output: ${{ env.SVG }}
      - if: steps.stats.outputs.changed == 'true'
        uses: actions/upload-artifact@v7
        with:
          name: repo-stats
          path: ${{ env.SVG }}
  publish:
    needs: generate
    if: needs.generate.outputs.changed == 'true'
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v7
        with:
          ref: ${{ github.ref_name }}
      - uses: actions/download-artifact@v8
        with:
          name: repo-stats
          path: ${{ runner.temp }}/repo-stats
      - env:
          BRANCH: ${{ github.ref_name }}
          BASE: ${{ needs.generate.outputs.sha }}
        run: |
          [ "$(git rev-parse HEAD)" = "$BASE" ] || { echo "::error::the branch moved, start a new run"; exit 1; }
          mkdir -p -- "$(dirname -- "$SVG")"
          cp -- "$RUNNER_TEMP/repo-stats/$(basename -- "$SVG")" "$SVG"
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git --literal-pathspecs add -- "$SVG"
          git commit -m "docs: update repo stats"
          git push origin "HEAD:refs/heads/$BRANCH"
```
