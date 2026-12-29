# Getting started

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

Python 3.12 or newer is required.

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

`python -m repo_stats <command> <repository> [options]` is the same CLI. Always pass `--output_path`, otherwise caches and results land in the folder that holds the package: `src/` of the clone after `pip install -e .`, `site-packages` otherwise.

## Running in GitHub Actions

The built-in token is enough for public repositories:

```yaml
- run: |
    mkdir -p ./stats
    repostat scrape ${{ github.repository }} --output_path ./stats
  env:
    GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

When `scrape` reaches the [request limit](how-it-works.md#scraping-is-incremental), it saves the finished items and exits with an error, but a hosted runner deletes the folder when the job ends. To continue in the next run, store `./stats` between runs, for example in the Actions cache, in a step that also runs after a failure.
