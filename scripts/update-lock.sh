#!/usr/bin/env bash
# Regenerate pixi.lock in a datalad run commit.
# With UPDATE (space-separated package names) run `pixi update <names>`, which
# also applies manifest edits, instead of `pixi lock`.
# Writes `command` (what datalad runs) and `committed` (whether HEAD moved) to
# $GITHUB_OUTPUT.
# Env: BOT_NAME, BOT_EMAIL, UPDATE (optional), PIXI (optional) path to pixi.
set -euo pipefail

here="$(dirname "${BASH_SOURCE[0]}")"
manifest="$(bash "$here/manifest.sh")"

# `datalad run` joins its arguments into a string for a shell, so names are
# validated first. They come from the workflow, but never echo the value.
cmd=(pixi lock)
if [[ -n "${UPDATE:-}" ]]; then
    read -r -a names <<< "$(tr -s '[:space:]' ' ' <<< "$UPDATE")"
    # Blank input would make `pixi update` touch every package.
    if [[ ${#names[@]} -eq 0 ]]; then
        echo "::error::The update input has no package names"
        exit 1
    fi
    for name in "${names[@]}"; do
        if ! [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
            echo "::error::Invalid package name in the update input"
            exit 1
        fi
    done
    cmd=(pixi update "${names[@]}")
fi

# A git dependency makes pixi create an untracked .pixi/ that `datalad run`
# would commit with the lock. Exclude it locally, leaving the repository as is.
exclude="$(git rev-parse --git-path info/exclude)"
mkdir -p "$(dirname "$exclude")"
if ! grep -qxF '.pixi/' "$exclude" 2> /dev/null; then
    # A missing trailing newline would join .pixi/ onto the last line.
    [[ ! -s "$exclude" || -z "$(tail -c1 "$exclude")" ]] || echo >> "$exclude"
    echo '.pixi/' >> "$exclude"
fi

head_before="$(git rev-parse HEAD)"
git config user.name "$BOT_NAME"
git config user.email "$BOT_EMAIL"
"${PIXI:-pixi}" exec datalad run -i pixi.lock -i "$manifest" -o pixi.lock -- "${cmd[@]}"

committed=false
[[ "$(git rev-parse HEAD)" != "$head_before" ]] && committed=true
echo "command=${cmd[*]}" >> "$GITHUB_OUTPUT"
echo "committed=$committed" >> "$GITHUB_OUTPUT"
