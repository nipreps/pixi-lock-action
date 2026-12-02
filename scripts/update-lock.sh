#!/usr/bin/env bash
# Regenerate pixi.lock in a datalad run commit.
# Env: BOT_NAME, BOT_EMAIL, PIXI (optional) path to pixi.
set -euo pipefail

here="$(dirname "${BASH_SOURCE[0]}")"
manifest="$(bash "$here/manifest.sh")"

git config user.name "$BOT_NAME"
git config user.email "$BOT_EMAIL"
"${PIXI:-pixi}" exec datalad run -i pixi.lock -i "$manifest" -o pixi.lock -- pixi lock
