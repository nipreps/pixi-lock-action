#!/usr/bin/env bash
# Usage: validate-artifact.sh <zip> <patch-out>
# Check that the artifact holds exactly pixi-lock.patch and pr-number, extract
# the patch to <patch-out>, and write pr_number=<n> to $GITHUB_OUTPUT.
# Entry names and contents are untrusted and never printed.
set -euo pipefail

zip="$1"
patch_out="$2"

if ! entries=$(unzip -Z1 "$zip" 2> /dev/null | LC_ALL=C sort); then
    echo "::error::Artifact is not a readable zip file."
    exit 1
fi
if [[ "$entries" != $'pixi-lock.patch\npr-number' ]]; then
    count=$(printf '%s\n' "$entries" | grep -c '' || true)
    echo "::error::Unexpected artifact contents: found $count entries, expected pixi-lock.patch and pr-number."
    exit 1
fi
pr_number=$(unzip -p "$zip" pr-number | head -c 16) || true
if ! [[ "$pr_number" =~ ^[0-9]{1,10}$ ]]; then
    echo "::error::PR number is not numeric"
    exit 1
fi
# The artifact is small but may expand without bound; stop reading past the
# cap. A truncated or corrupt patch is left for git apply to reject.
max_bytes=$((16 * 1024 * 1024))
unzip -p "$zip" pixi-lock.patch | head -c "$((max_bytes + 1))" > "$patch_out" || true
if (($(wc -c < "$patch_out") > max_bytes)); then
    rm -f "$patch_out"
    echo "::error::Patch is larger than 16 MiB"
    exit 1
fi
echo "pr_number=$pr_number" >> "$GITHUB_OUTPUT"
