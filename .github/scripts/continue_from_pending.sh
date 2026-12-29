#!/usr/bin/env bash
# Take the SVG from the update branch of `publish-stats.yml`, or from the base branch when no update is pending.
# Runs in the checkout of the caller. Needs BASE, BRANCH, SVG and GH_TOKEN next to the variables of GitHub Actions.
set -euo pipefail
# a pending pull request can be merged after the checkout, so the file to continue from is taken as it is now
continue_from_base() {
  current=$(git ls-remote --heads origin "refs/heads/$BASE") # empty when the run started from a tag
  if [ -n "$current" ]; then
    git fetch -q --no-tags --depth=1 origin "refs/heads/$BASE"
    git reset -q --hard FETCH_HEAD
  fi
  exit 0
}
found=0
tip=$(git ls-remote --exit-code --heads origin "refs/heads/$BRANCH" | cut -f1) || found=$?
if [ "$found" -eq 2 ]; then
  continue_from_base # no update is pending, so the current branch holds the newest file
elif [ "$found" -ne 0 ]; then
  echo "::error::could not look up the branch $BRANCH"
  exit "$found"
fi
# one line per pull request from this branch: state, base, last commit
pulls=$(gh api --method GET "repos/$GITHUB_REPOSITORY/pulls" --paginate \
  -f state=all -f per_page=100 -f head="$GITHUB_REPOSITORY_OWNER:$BRANCH" \
  --jq ".[] | select(.head.repo.full_name == \"$GITHUB_REPOSITORY\") | [.state, .base.ref, .head.sha] | @tsv")
# the empty strings make awk compare text: it would take the branches 3.1 and 3.10 for equal numbers
other=$(awk -F '\t' -v base="$BASE" '$1 == "open" && ($2 "") != (base "") { print $2; exit }' <<< "$pulls")
if [ -n "$other" ]; then
  echo "::error::$BRANCH has an open pull request into $other; set another branch input for runs on $BASE"
  exit 1
fi
if ! grep -q "^open" <<< "$pulls" && grep -q "^closed.*$tip\$" <<< "$pulls"; then
  echo "$BRANCH is left over from a merged or closed pull request, continuing from the file on $BASE"
  continue_from_base
fi
git fetch --no-tags --depth=1 origin "refs/heads/$BRANCH"
if git cat-file -e "FETCH_HEAD:$SVG" 2> /dev/null; then
  git --literal-pathspecs checkout FETCH_HEAD -- "$SVG"
fi
