#!/usr/bin/env bash
# Write stale=true|false to $GITHUB_OUTPUT, then leave a clean tree.
# Env: PIXI (optional) path to pixi.
set -euo pipefail

if "${PIXI:-pixi}" lock --check; then
    echo "stale=false" >> "$GITHUB_OUTPUT"
else
    echo "stale=true" >> "$GITHUB_OUTPUT"
fi
# Leave a clean tree for datalad run to record the update
git checkout -- pixi.lock
