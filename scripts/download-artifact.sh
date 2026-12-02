#!/usr/bin/env bash
# Usage: download-artifact.sh <zip-out>
# Download the run's pixi-lock artifact whole and write found=true|false to
# $GITHUB_OUTPUT. Its entry names are untrusted, so nothing is extracted here.
# Env: GH_TOKEN, RUN_ID, GITHUB_REPOSITORY.
set -euo pipefail

zip_out="$1"

id=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$RUN_ID/artifacts?name=pixi-lock" \
    --jq '[.artifacts[].id] | if length == 1 then .[0] else empty end')
if [[ -z "$id" ]]; then
    echo "No pixi-lock artifact; nothing to push."
    echo "found=false" >> "$GITHUB_OUTPUT"
    exit 0
fi
gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$zip_out"
echo "found=true" >> "$GITHUB_OUTPUT"
