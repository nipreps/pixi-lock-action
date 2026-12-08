#!/usr/bin/env bash
# Regenerate pixi.lock in a datalad run commit.
# Env: BOT_NAME, BOT_EMAIL, PIXI (optional) path to pixi.
set -euo pipefail

here="$(dirname "${BASH_SOURCE[0]}")"
manifest="$(bash "$here/manifest.sh")"

# A git dependency makes pixi create an untracked .pixi/ that `datalad run`
# would commit with the lock. Exclude it locally, leaving the repository as is.
exclude="$(git rev-parse --git-path info/exclude)"
mkdir -p "$(dirname "$exclude")"
if ! grep -qxF '.pixi/' "$exclude" 2> /dev/null; then
    # A missing trailing newline would join .pixi/ onto the last line.
    [[ ! -s "$exclude" || -z "$(tail -c1 "$exclude")" ]] || echo >> "$exclude"
    echo '.pixi/' >> "$exclude"
fi

git config user.name "$BOT_NAME"
git config user.email "$BOT_EMAIL"
"${PIXI:-pixi}" exec datalad run -i pixi.lock -i "$manifest" -o pixi.lock -- pixi lock
