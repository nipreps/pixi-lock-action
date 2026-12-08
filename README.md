# pixi-lock-action

Check that `pixi.lock` is up to date on pull requests.
When it is stale, a second workflow commits the regenerated lock to the PR branch.

## Usage

Two workflow files: `check` runs on the PR, `push` runs afterward with write access.

`.github/workflows/pixi-lock.yml`:

```yaml
name: Pixi lock

on:
  pull_request:
    paths:
      - pixi.toml
      - pyproject.toml
      - pixi.lock

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number }}
  cancel-in-progress: true

jobs:
  check-lockfile:
    runs-on: ubuntu-slim
    steps:
      - uses: nipreps/pixi-lock-action/check@v1
        with:
          bot-name: nipreps[bot]
          bot-email: bot@nipreps.org
```

`.github/workflows/pixi-lock-push.yml`:

```yaml
name: Pixi lock push

on:
  workflow_run: # zizmor: ignore[dangerous-triggers]
    workflows: ["Pixi lock"]
    types: [completed]

permissions: {}

jobs:
  push-lockfile:
    if: >-
      github.event.workflow_run.event == 'pull_request' &&
      github.event.workflow_run.conclusion == 'failure'
    runs-on: ubuntu-slim
    permissions:
      contents: write
      actions: read
      pull-requests: read
    steps:
      - uses: nipreps/pixi-lock-action/push@v1
        with:
          bot-name: nipreps[bot]
          bot-email: bot@nipreps.org
```

Notes:

- `workflows: ["Pixi lock"]` must equal the `name:` of the check workflow.
- Keep the job `if:`. Composite actions can't set job conditions, so without it the push job fails (instead of skipping) on runs from other events, and runs needlessly on successful checks.
- `bot-name` and `bot-email` are optional and default to `github-actions[bot]`.
- Pin both actions by SHA (`@<sha> # v1.0.0`) with `uvx gha-update`.

## Keeping dependencies current

Set `update` to a space-separated list of packages in both workflows.
On every PR, `check` then runs `pixi update` on them and fails if `pixi.lock` changed, so `push` commits it as `Update pixi.lock`, with no datalad record.
Git-branch dependencies and new releases within the manifest's bounds land automatically.
`update` needs v1.1.0 or later; an older pin ignores it with an "Unexpected input" warning.
Set `update` in the push workflow on the default branch first.
`push` runs from the default branch's workflow file, so otherwise the PR that adds `update` gets a `pixi lock` run record over a `pixi update` result.

```yaml
name: Pixi lock

on:
  pull_request:

permissions:
  contents: read

jobs:
  check-lockfile:
    runs-on: ubuntu-slim
    steps:
      - uses: nipreps/pixi-lock-action/check@v1
        with:
          update: nireports niworkflows sdcflows smriprep
```

```yaml
# pixi-lock-push.yml
jobs:
  push-lockfile:
    # ...
    steps:
      - uses: nipreps/pixi-lock-action/push@v1
        with:
          update: nireports niworkflows sdcflows smriprep
```

- Drop the `paths:` filter from `check`: a moved branch changes no file.
- The manifest's bounds limit how far updates go. `--pinning-strategy` does not.
- `pixi update` installs environments, because it can't resolve PyPI dependencies without them. `check` does this on every PR, so large environments may need a bigger runner than `ubuntu-slim`.
- Names must match `^[A-Za-z0-9][A-Za-z0-9._-]*$`, and a name that is not a dependency fails the job.

## Inputs

| Input          | Action          | Default                                                 | Description                                                                                     |
| -------------- | --------------- | ------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `pixi-version` | `check`         | `v0.85.0`                                               | Version of pixi to install.                                                                     |
| `bot-name`     | `check`, `push` | `github-actions[bot]`                                   | Author and committer name of the commit.                                                        |
| `bot-email`    | `check`, `push` | `41898282+github-actions[bot]@users.noreply.github.com` | Author and committer email of the commit.                                                       |
| `update`       | `check`, `push` | `""`                                                    | Space-separated packages to keep current with `pixi update`. Set the same list in both actions. |

## Updating

`check` runs from the PR's workflow file and `push` from the default branch's, so a pin-bump PR pairs a new `check` with the old `push`.
The artifact between them is frozen for all of v1, but bump both pins together anyway.
To make Dependabot do so, group them:

```yaml
updates:
  - package-ecosystem: github-actions
    directory: /
    schedule:
      interval: monthly
    groups:
      pixi-lock-action:
        patterns:
          - nipreps/pixi-lock-action*
```

## How it works

1. `check` runs on `pull_request` with a read-only token. It runs `pixi lock --check`.
   If the lock is stale, it regenerates it with `datalad run` and uploads a patch artifact named `pixi-lock`, then fails the job.
   With `update`, it instead runs `pixi update <names>` under `datalad run` and fails if that changed the lock.
2. `push` runs on `workflow_run`, after the check fails. It downloads the artifact, commits the patch to the PR branch, and pushes.
   On a fork PR, it pushes only if the author allows edits from maintainers, and otherwise skips with a notice.
   Forks owned by an organization cannot allow them.

## Security model

- `check` runs PR code with a read-only token. It fails unless the event is `pull_request`, which catches `pull_request_target`.
- `push` never runs PR code. Its scripts are copied out before the PR head is checked out, and it fails unless triggered by a `pull_request` run via `workflow_run`.
- `push` treats the artifact as untrusted. It validates:
  - the artifact has exactly two entries, the patch (at most 16 MiB) and a numeric PR number;
  - the PR is open, and its head SHA, repository and ref match the triggering run;
  - the PR head is not the base repository's default branch;
  - the patch changes only the content of `pixi.lock`.
- The commit message is written by `push`, never taken from the patch.
- `update` names must match `^[A-Za-z0-9][A-Za-z0-9._-]*$`; `check` validates them before running pixi, and a blank value is an error.
  With `update` set, `push` commits `Update pixi.lock` with no datalad record, since it cannot know which list `check` ran.
- The push is refused if the PR branch has moved, been reset or been deleted since the check.
- Anyone can open a PR from an existing branch of the repository, and `push` commits a stale lock to it.
  Protect release branches with a rule that blocks direct pushes.
- The regenerated `pixi.lock` comes from the PR's own code: its manifest and `pixi lock`, or `pixi update` with `update`.
  Review it like the rest of the PR: the bot author and the datalad record do not vouch for it.
  Without `update`, `datalad rerun` re-solves it honestly; with it there is no record to rerun.
- Untrusted text (entry names, patch summaries, PR titles, refs) is not logged.
- Triggers are checked, token permissions are not: GitHub has no API to read them.
  Under `pull_request`, fork PRs get a read-only token anyway,
  and same-repo PR authors can already push to the repository, so an over-grant on `check` adds little.
- `push` pushes with `GITHUB_TOKEN`.
  On a same-repository PR it triggers no CI: push another commit, or close and reopen the PR, to run checks.
  On a fork PR, checks run, but may need a maintainer's approval.
- Reference `push` only by a pinned remote ref, never `uses: ./push`: after the PR checkout, `./` is PR code.

## Requirements

- A `pixi.toml` or `pyproject.toml` at the repository root (`pixi.toml` wins if both exist).
- A committed `pixi.lock` at the root.

## Development

```console
$ pixi run test
$ pixi run test -m "not network"
$ pre-commit install
```

Tests marked `network` need conda-forge and PyPI access.
