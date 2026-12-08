#!/usr/bin/env bash
# Usage: validate-pr.sh <pr-json>
# Check the pull request API response against the workflow run and write
# push=true, head_ref and clone_url to $GITHUB_OUTPUT, or push=false if the
# token cannot push to the head. Values from the API are untrusted
# and never printed.
# Env: RUN_HEAD_SHA, RUN_HEAD_REPO, RUN_HEAD_BRANCH, PR_NUMBER,
# UPDATE (optional; only whether it is set).
set -euo pipefail

pr_json="$1"

# Missing or null fields (such as the head repository of a deleted fork)
# become empty strings, which fail the checks below with fixed messages
field() {
    jq -r "$1 // \"\"" "$pr_json" 2> /dev/null || true
}
state=$(field .state)
head_sha=$(field .head.sha)
head_repo=$(field .head.repo.full_name)
head_ref=$(field .head.ref)
clone_url=$(field .head.repo.clone_url)
base_repo=$(field .base.repo.full_name)
default_branch=$(field .base.repo.default_branch)
maintainer_can_modify=$(field .maintainer_can_modify)

if [[ "$state" != open ]]; then
    echo "::error::PR #$PR_NUMBER is not open"
    exit 1
fi
# The PR must be the one the run tested, not another with the same head.
# Missing values must not match each other, so require them non-empty.
if [[ -z "$head_sha" || -z "$head_repo" || -z "$head_ref" ]] ||
    [[ "$head_sha" != "$RUN_HEAD_SHA" || "$head_repo" != "$RUN_HEAD_REPO" || "$head_ref" != "$RUN_HEAD_BRANCH" ]]; then
    echo "::error::PR #$PR_NUMBER head does not match the workflow run"
    exit 1
fi
# Never push to the default branch: an outsider can open a PR whose head is
# the base repository's own default branch. An unknown default branch fails.
if [[ "$head_repo" == "$base_repo" ]] &&
    { [[ -z "$default_branch" ]] || [[ "$head_ref" == "$default_branch" ]]; }; then
    echo "::error::PR #$PR_NUMBER head is the default branch"
    exit 1
fi
if ! git check-ref-format "refs/heads/$head_ref"; then
    echo "::error::Invalid head ref"
    exit 1
fi
if ! [[ "$clone_url" =~ ^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git$ ]]; then
    echo "::error::Unexpected clone URL"
    exit 1
fi
# GITHUB_TOKEN can push to a fork only if it allows edits from maintainers
if [[ "$head_repo" != "$base_repo" && "$maintainer_can_modify" != true ]]; then
    if [[ -n "${UPDATE:-}" ]]; then
        todo="Update pixi.lock"
    else
        todo="Run \`pixi lock\`"
    fi
    echo "::notice::PR #$PR_NUMBER does not allow edits from maintainers, so pixi.lock is not pushed. $todo and commit the result."
    echo "push=false" >> "$GITHUB_OUTPUT"
    exit 0
fi
{
    echo "push=true"
    echo "head_ref=$head_ref"
    echo "clone_url=$clone_url"
} >> "$GITHUB_OUTPUT"
