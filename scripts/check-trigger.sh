#!/usr/bin/env bash
# Usage: check-trigger.sh <check|push>
# Fail unless the calling workflow runs on the event this action expects.
set -euo pipefail

case "${1:-}" in
check)
    if [ "${GITHUB_EVENT_NAME:-}" != "pull_request" ]; then
        echo "::error::The check action must run on 'on: pull_request', never 'pull_request_target'."
        exit 1
    fi
    ;;
push)
    if [ "${GITHUB_EVENT_NAME:-}" != "workflow_run" ] || [ "${RUN_EVENT:-}" != "pull_request" ]; then
        echo "::error::The push action must run on 'on: workflow_run' for a workflow triggered by a 'pull_request' run."
        exit 1
    fi
    ;;
*)
    echo "usage: check-trigger.sh <check|push>" >&2
    exit 2
    ;;
esac
