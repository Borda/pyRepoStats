# How it works

## Scraping is incremental

The `scrape` command first asks GitHub for the cheap listing of all issues and PRs, then compares the `updated_at` stamp of each item with the cache. Only new or changed items get a detailed request for comments and reviews. The cache is written as `dump-github_<owner>-<repo>.json` in the output folder at the end of the run, in one step, so an interrupted run loses its progress but keeps the previous cache. The folder must be writable, not only the file.

![Incremental cache: only new or changed items are fetched](images/incremental-cache.svg)

If GitHub rate-limits the initial issue and PR listing, the scrape exits before saving any new progress. If the limit is reached while fetching details and resets within a minute, the run waits. Otherwise it saves the finished items and ends with an error, and a `scrape` after the reset fetches only the unfinished ones; an earlier one stops again. When GitHub itself names a waiting time (`Retry-After`), the run waits that long, even if it is more than a minute. `analyze --offline false` has the same limits.

One failed item does not end the scrape: the run goes on with the other items, and the next `scrape` tries the failed one again. After three connection failures in a row, however, the run requests no more items and saves what it has.

## Analysis filters out the noise

By default, `analyze` reads the cache without contacting GitHub. Set `--offline false` to refresh the cache from GitHub before computing the results. Comments from bots (for example `dependabot[bot]`, `codecov`, `stale`), low-value messages such as "LGTM" or "Thanks", and anything outside the `--date_from` / `--date_to` window are dropped before the numbers are computed.

![Analyze flow: bot, spam and time filters feed per-user bars and a heatmap](images/analyze-flow.svg)
