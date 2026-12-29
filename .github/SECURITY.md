# Security policy

## Supported versions

Security fixes go into the latest release. Older releases are handled case by case, so please upgrade first. If you pin the repo stats action to a tag or a commit, move the pin to get a fix.

## Reporting a vulnerability

**Please do not report a vulnerability in a public issue, discussion or pull request.** Use one of these private ways:

1. An email to the maintainer at j.borovec+github@gmail.com, with `pyRepoStats security` in the subject.
1. The **Report a vulnerability** button on the [Security tab](https://github.com/Borda/pyRepoStats/security), if it is shown there.

Please include:

- what an attacker could do, and what they need for it
- the steps, command or workflow that show the problem
- the affected version, tag or commit
- a suggested fix, if you have one

Leave out real tokens and private repository data. If a token was exposed, revoke it first.

This is a spare-time project, so there is no guaranteed response time. We will confirm your report, keep you informed about the fix, and credit you in the release notes unless you prefer otherwise.

## What matters most here

- a token that ends up in the output, a log, the cache or the SVG
- a crafted input, API answer or existing SVG that runs code, injects markup, or writes outside the workspace
- a workflow of this repository, `publish-stats.yml` included, that gives more access than its caller granted

## Using the tools safely

- Prefer `gh auth login` or an environment variable over `--auth_token`; see [Authentication](https://borda.github.io/pyRepoStats/authentication/).
- Pin the action and the reusable workflow to a full commit SHA in production.
- Grant only the permissions that the [publishing recipes](https://borda.github.io/pyRepoStats/action-publishing/) list.
