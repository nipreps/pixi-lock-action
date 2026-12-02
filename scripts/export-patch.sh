#!/usr/bin/env bash
# Usage: export-patch.sh <out-dir>
# Export HEAD as a patch plus the PR number.
# Env: HEAD_SHA (the PR head), PR_NUMBER.
set -euo pipefail

out="$1"

# datalad run makes no commit when pixi lock changes nothing, as after
# a transient check failure; exporting HEAD would export the PR head
if [[ "$(git rev-parse HEAD~1)" != "$HEAD_SHA" ]]; then
    echo "::error file=pixi.lock::pixi lock --check failed, but pixi lock changed nothing; re-run this job."
    exit 1
fi
mkdir -p "$out"
git format-patch --binary -1 --stdout > "$out/pixi-lock.patch"
printf '%s\n' "$PR_NUMBER" > "$out/pr-number"
