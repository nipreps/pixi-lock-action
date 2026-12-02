#!/usr/bin/env bash
# Push HEAD to the PR branch, authenticating with a masked basic-auth header.
# Quiet, so the untrusted URL and ref are not logged.
# Env: GH_TOKEN, CLONE_URL, HEAD_REF, HEAD_SHA.
set -euo pipefail

# Pushes made with GITHUB_TOKEN trigger no workflows in this repository, so
# on a same-repository PR checks do not run on this commit until the PR is
# updated or reopened. Fork PRs get runs, which may await approval.
auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
echo "::add-mask::$auth"
# The lease refuses the push unless the branch is still at the checked head,
# so a branch deleted or reset since the check is not recreated or restored
if ! git -c "http.https://github.com/.extraheader=AUTHORIZATION: basic $auth" \
    push -q --force-with-lease="refs/heads/$HEAD_REF:$HEAD_SHA" \
    "$CLONE_URL" "HEAD:refs/heads/$HEAD_REF"; then
    echo "::error::Push refused: the PR branch has changed since the check, or the token cannot push to it."
    exit 1
fi
