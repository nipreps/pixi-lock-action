#!/usr/bin/env bash
# Print the pixi manifest of the repository in the current directory.
# pixi.toml wins over pyproject.toml, as it does in pixi.
set -euo pipefail

if [ -f pixi.toml ]; then
    echo pixi.toml
elif [ -f pyproject.toml ]; then
    echo pyproject.toml
else
    echo "::error::No pixi.toml or pyproject.toml found at the repository root."
    exit 1
fi
