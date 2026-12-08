#!/usr/bin/env bash
# Usage: apply-patch.sh <patch>
# Apply an untrusted pixi.lock patch to the checked-out PR head as one commit
# authored and committed by the bot. Only the patch's diff is used; its author
# and message are ignored, because a forged datalad record would run on
# `datalad rerun`. Nothing derived from the patch is printed.
# In update mode (UPDATE non-empty) the commit has no datalad record: push
# cannot know which package list check ran, so a record could be wrong.
# Env: HEAD_SHA, BOT_NAME, BOT_EMAIL, UPDATE (optional; only whether it is set).
set -euo pipefail

patch="$1"
here="$(dirname "${BASH_SOURCE[0]}")"

# The patch must modify pixi.lock and nothing else: no other paths, renames,
# deletions or mode changes. Binary patches report "-" for the line counts.
lock_only=$'^([0-9]+|-)\t([0-9]+|-)\tpixi\\.lock$'
if ! numstat=$(git apply --numstat "$patch" 2> /dev/null) ||
    ! summary=$(git apply --summary "$patch" 2> /dev/null) ||
    ! [[ "$numstat" =~ $lock_only ]] ||
    [[ -n "$summary" ]]; then
    echo "::error::Patch must modify only pixi.lock"
    exit 1
fi

manifest="$(bash "$here/manifest.sh")"

if ! git apply --index "$patch" 2> /dev/null; then
    echo "::error::Patch does not apply to the PR head"
    exit 1
fi

if [[ -n "${UPDATE:-}" ]]; then
    message="Update pixi.lock"
else
    message=$(
        cat << 'EOF2'
[DATALAD RUNCMD] pixi lock

=== Do not change lines below ===
{
 "chain": [],
 "cmd": "pixi lock",
 "exit": 0,
 "extra_inputs": [],
 "inputs": [
  "pixi.lock",
  "@MANIFEST@"
 ],
 "outputs": [
  "pixi.lock"
 ],
 "pwd": "."
}
^^^ Do not change lines above ^^^
EOF2
    )
    message="${message//@MANIFEST@/$manifest}"
fi
git -c user.name="$BOT_NAME" -c user.email="$BOT_EMAIL" commit -q -m "$message"

# Re-check the commit: one commit on the PR head,
# changing only the content of pixi.lock
if [[ "$(git rev-parse HEAD~1)" != "$HEAD_SHA" ]] ||
    [[ "$(git diff --name-status HEAD~1 HEAD)" != $'M\tpixi.lock' ]] ||
    [[ -n "$(git diff --summary HEAD~1 HEAD)" ]]; then
    echo "::error::Applied commit must modify only pixi.lock"
    exit 1
fi
