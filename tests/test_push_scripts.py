import json
import subprocess
import zipfile
from pathlib import Path

import pytest
from conftest import git, read_outputs, run_script

PATCH_NAME = "pixi-lock.patch"


def _zip(path: Path, entries: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


def _combined(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


# validate-artifact.sh


@pytest.fixture
def artifact(tmp_path):
    def make(entries: dict[str, str | bytes] | None = None) -> tuple[Path, Path, Path]:
        if entries is None:
            entries = {PATCH_NAME: "patch body\n", "pr-number": "42\n"}
        return _zip(tmp_path / "a.zip", entries), tmp_path / "out.patch", tmp_path / "output"

    return make


def _validate_artifact(zip_path, patch_out, output):
    output.touch()
    return run_script(
        "validate-artifact.sh",
        str(zip_path),
        str(patch_out),
        env={"GITHUB_OUTPUT": str(output)},
    )


def test_valid_artifact(artifact):
    zip_path, patch, output = artifact()
    result = _validate_artifact(zip_path, patch, output)
    assert result.returncode == 0, _combined(result)
    assert patch.read_text() == "patch body\n"
    assert read_outputs(output) == {"pr_number": "42"}


def test_extra_entry(artifact):
    entries = {PATCH_NAME: "x", "pr-number": "42\n", "extra": "x"}
    result = _validate_artifact(*artifact(entries))
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_missing_entry(artifact):
    result = _validate_artifact(*artifact({PATCH_NAME: "x"}))
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_entry_names_not_logged(artifact):
    entries = {PATCH_NAME: "x", "pr-number": "42\n", "::warning::pwned": "x"}
    result = _validate_artifact(*artifact(entries))
    assert result.returncode == 1
    assert "pwned" not in _combined(result)


def test_not_a_zip(artifact):
    zip_path, patch, output = artifact()
    zip_path.write_text("not a zip")
    result = _validate_artifact(zip_path, patch, output)
    assert result.returncode == 1
    assert "::error::" in result.stdout


@pytest.mark.parametrize("number", ["abc", "12345678901", "", "1;id"])
def test_pr_number(artifact, number):
    result = _validate_artifact(*artifact({PATCH_NAME: "x", "pr-number": number}))
    assert result.returncode == 1
    assert "::error::" in result.stdout


MAX_PATCH = 16 * 1024 * 1024


def _deflated(tmp_path, size):
    # Deflated, the patch is a few KiB: a small artifact can expand to fill the disk
    zip_path = tmp_path / "a.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(PATCH_NAME, b"x" * size)
        z.writestr("pr-number", "42\n")
    return zip_path, tmp_path / "out.patch", tmp_path / "output"


def test_patch_at_size_limit(tmp_path):
    zip_path, patch, output = _deflated(tmp_path, MAX_PATCH)
    result = _validate_artifact(zip_path, patch, output)
    assert result.returncode == 0, _combined(result)
    assert patch.stat().st_size == MAX_PATCH


def test_patch_over_size_limit(tmp_path):
    zip_path, patch, output = _deflated(tmp_path, MAX_PATCH + 1)
    result = _validate_artifact(zip_path, patch, output)
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert not patch.exists()
    assert read_outputs(output) == {}


# validate-pr.sh

RUN = {
    "RUN_HEAD_SHA": "a" * 40,
    "RUN_HEAD_REPO": "fork/repo",
    "RUN_HEAD_BRANCH": "feature/x",
    "PR_NUMBER": "42",
}
CLONE_URL = "https://github.com/fork/repo.git"


def _pr(**overrides) -> dict:
    head = {
        "sha": RUN["RUN_HEAD_SHA"],
        "ref": RUN["RUN_HEAD_BRANCH"],
        "repo": {"full_name": RUN["RUN_HEAD_REPO"], "clone_url": CLONE_URL},
    }
    base = {"repo": {"full_name": "owner/repo", "default_branch": "main"}}
    pr = {"state": "open", "head": head, "base": base, "maintainer_can_modify": True}
    for key, value in overrides.items():
        # head["repo"] is an object: repo and clone_url set its fields
        if key == "repo":
            head["repo"]["full_name"] = value
        elif key == "clone_url":
            head["repo"]["clone_url"] = value
        elif key in head:
            head[key] = value
        else:
            pr[key] = value
    return pr


def _validate_pr(tmp_path, pr, **run):
    pr_json = tmp_path / "pr.json"
    pr_json.write_text(json.dumps(pr))
    output = tmp_path / "output"
    output.touch()
    result = run_script(
        "validate-pr.sh",
        str(pr_json),
        env={**RUN, **run, "GITHUB_OUTPUT": str(output)},
    )
    return result, output


@pytest.mark.parametrize("ref", ["main", "feature/x", "ünï"])
def test_valid_pr(tmp_path, ref):
    result, output = _validate_pr(tmp_path, _pr(ref=ref), RUN_HEAD_BRANCH=ref)
    assert result.returncode == 0, _combined(result)
    assert read_outputs(output) == {"head_ref": ref, "clone_url": CLONE_URL, "push": "true"}


@pytest.mark.parametrize("value", [False, None], ids=["false", "null"])
@pytest.mark.parametrize("update", ["", "nireports"])
def test_fork_without_maintainer_edits(tmp_path, value, update):
    # The token cannot push to a fork that does not allow edits from maintainers
    result, output = _validate_pr(tmp_path, _pr(maintainer_can_modify=value), UPDATE=update)
    assert result.returncode == 0, _combined(result)
    assert "::notice::" in result.stdout
    if update:
        assert "Update pixi.lock and commit the result." in result.stdout
        assert "`pixi lock`" not in result.stdout
    else:
        assert "Run `pixi lock` and commit the result." in result.stdout
    assert read_outputs(output) == {"push": "false"}


def test_same_repo_without_maintainer_edits(tmp_path):
    # GitHub reports false for same-repository PRs, which need no permission
    pr = _pr(maintainer_can_modify=False)
    pr["head"]["repo"]["full_name"] = "owner/repo"
    result, output = _validate_pr(tmp_path, pr, RUN_HEAD_REPO="owner/repo")
    assert result.returncode == 0, _combined(result)
    assert read_outputs(output)["push"] == "true"


def test_closed_pr(tmp_path):
    result, _ = _validate_pr(tmp_path, _pr(state="closed"))
    assert result.returncode == 1
    assert "::error::" in result.stdout


@pytest.mark.parametrize(
    "override",
    [{"sha": "b" * 40}, {"repo": "other/repo"}, {"ref": "other"}],
    ids=["sha", "repo", "ref"],
)
def test_head_mismatch(tmp_path, override):
    result, _ = _validate_pr(tmp_path, _pr(**override))
    assert result.returncode == 1
    assert "does not match the workflow run" in result.stdout


@pytest.mark.parametrize("default_branch", ["feature/x", None], ids=["default", "unknown"])
def test_default_branch_head(tmp_path, default_branch):
    pr = _pr()
    pr["head"]["repo"]["full_name"] = "owner/repo"
    pr["base"]["repo"]["default_branch"] = default_branch
    result, _ = _validate_pr(tmp_path, pr, RUN_HEAD_REPO="owner/repo")
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "owner/repo" not in result.stdout


def test_bad_ref(tmp_path):
    result, _ = _validate_pr(tmp_path, _pr(ref="a..b"), RUN_HEAD_BRANCH="a..b")
    assert result.returncode == 1
    assert "::error::Invalid head ref" in result.stdout


@pytest.mark.parametrize("url", ["http://github.com/a/b.git", "git@github.com:a/b.git"])
def test_bad_clone_url(tmp_path, url):
    result, _ = _validate_pr(tmp_path, _pr(clone_url=url))
    assert result.returncode == 1
    assert "::error::Unexpected clone URL" in result.stdout


def test_deleted_head_repo(tmp_path):
    pr = _pr()
    pr["head"]["repo"] = None
    # A null head repository reaches the run as an empty string
    result, _ = _validate_pr(tmp_path, pr, RUN_HEAD_REPO="")
    assert result.returncode == 1
    assert "does not match the workflow run" in result.stdout
    assert "jq:" not in _combined(result)


# apply-patch.sh

BOT = {"BOT_NAME": "Bot Name", "BOT_EMAIL": "bot@example.com"}


@pytest.fixture(params=["pyproject.toml", "pixi.toml"])
def lock_repo(request, git_repo) -> tuple[Path, str]:
    """A repository with a manifest and a committed pixi.lock."""
    (git_repo / request.param).write_text("[project]\n")
    (git_repo / "pixi.lock").write_text("old\n")
    git(git_repo, "add", request.param, "pixi.lock")
    git(git_repo, "commit", "-q", "-m", "add lock")
    return git_repo, request.param


def _make_patch(repo: Path, tmp_path: Path, edit, message="update lock") -> Path:
    """Commit ``edit(repo)``, export it with format-patch, and return to the base."""
    base = git(repo, "rev-parse", "HEAD")
    edit(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    patch = tmp_path / "in.patch"
    patch.write_text(git(repo, "format-patch", "--binary", "-1", "--stdout") + "\n")
    git(repo, "reset", "-q", "--hard", base)
    return patch


def _lock_edit(repo: Path) -> None:
    (repo / "pixi.lock").write_text("new\n")


def _apply(repo: Path, patch: Path, update: str = ""):
    return run_script(
        "apply-patch.sh",
        str(patch),
        env={"HEAD_SHA": git(repo, "rev-parse", "HEAD"), "UPDATE": update, **BOT},
        cwd=repo,
    )


def test_apply_lock_patch(lock_repo, tmp_path):
    repo, manifest = lock_repo
    base = git(repo, "rev-parse", "HEAD")
    patch = _make_patch(repo, tmp_path, _lock_edit)

    result = _apply(repo, patch)

    assert result.returncode == 0, _combined(result)
    assert git(repo, "rev-parse", "HEAD~1") == base
    assert (repo / "pixi.lock").read_text() == "new\n"
    assert git(repo, "log", "-1", "--format=%s") == "[DATALAD RUNCMD] pixi lock"
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "Bot Name <bot@example.com>|Bot Name <bot@example.com>"
    )
    body = git(repo, "log", "-1", "--format=%B")
    record = body.split("=== Do not change lines below ===\n")[1].split("\n^^^ Do not change")[0]
    data = json.loads(record)
    assert data["inputs"] == ["pixi.lock", manifest]
    assert data["outputs"] == ["pixi.lock"]
    assert data["cmd"] == "pixi lock"


def test_apply_update_mode(lock_repo, tmp_path):
    # push cannot know which packages check updated, so it records no command
    repo, _ = lock_repo
    base = git(repo, "rev-parse", "HEAD")
    patch = _make_patch(repo, tmp_path, _lock_edit)

    result = _apply(repo, patch, update="nireports niworkflows")

    assert result.returncode == 0, _combined(result)
    assert git(repo, "log", "-1", "--format=%B") == "Update pixi.lock"
    assert git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "Bot Name <bot@example.com>|Bot Name <bot@example.com>"
    )
    assert git(repo, "rev-parse", "HEAD~1") == base
    assert git(repo, "diff", "--name-status", "HEAD~1", "HEAD") == "M\tpixi.lock"


@pytest.mark.parametrize("update", ["", "nireports"])
def test_forged_message_ignored(lock_repo, tmp_path, update):
    repo, _ = lock_repo
    patch = _make_patch(repo, tmp_path, _lock_edit, message="[DATALAD RUNCMD] rm -rf /")
    assert "rm -rf" in patch.read_text()

    result = _apply(repo, patch, update=update)

    assert result.returncode == 0, _combined(result)
    message = git(repo, "log", "-1", "--format=%B")
    if update:
        assert message == "Update pixi.lock"
    else:
        assert message.startswith("[DATALAD RUNCMD] pixi lock\n")
    assert "rm -rf" not in message


def _other_path(repo):
    _lock_edit(repo)
    (repo / "evil.sh").write_text("x\n")


def _rename(repo):
    git(repo, "mv", "pixi.lock", "other.lock")


def _delete(repo):
    git(repo, "rm", "-q", "pixi.lock")


def _mode(repo):
    (repo / "pixi.lock").chmod(0o755)


@pytest.mark.parametrize("update", ["", "nireports"])
@pytest.mark.parametrize(
    "edit", [_other_path, _rename, _delete, _mode], ids=["other_path", "rename", "delete", "mode"]
)
def test_rejects(lock_repo, tmp_path, edit, update):
    repo, _ = lock_repo
    patch = _make_patch(repo, tmp_path, edit)
    base = git(repo, "rev-parse", "HEAD")

    result = _apply(repo, patch, update=update)

    assert result.returncode == 1
    assert "::error::Patch must modify only pixi.lock" in result.stdout
    assert git(repo, "rev-parse", "HEAD") == base
    assert git(repo, "status", "--porcelain") == ""


def test_rejected_paths_not_logged(lock_repo, tmp_path):
    repo, _ = lock_repo

    def edit(repo):
        _lock_edit(repo)
        (repo / "::error::pwned").write_text("x\n")

    patch = _make_patch(repo, tmp_path, edit)
    result = _apply(repo, patch)
    assert result.returncode == 1
    assert "pwned" not in _combined(result)


def test_rejects_patch_that_does_not_apply(lock_repo, tmp_path):
    repo, _ = lock_repo
    patch = _make_patch(repo, tmp_path, _lock_edit)
    (repo / "pixi.lock").write_text("diverged\n")
    git(repo, "commit", "-q", "-am", "diverge")

    result = _apply(repo, patch)

    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_recheck_rejects_wrong_head(lock_repo, tmp_path):
    repo, _ = lock_repo
    patch = _make_patch(repo, tmp_path, _lock_edit)
    parent = git(repo, "rev-parse", "HEAD~1")

    result = run_script(
        "apply-patch.sh",
        str(patch),
        env={"HEAD_SHA": parent, **BOT},
        cwd=repo,
    )

    assert result.returncode == 1
    assert "::error::Applied commit must modify only pixi.lock" in result.stdout


# push.sh

TOKEN = "ghs_secrettoken123"


@pytest.fixture
def pushed(git_repo, tmp_path):
    """A remote whose feature/x is the checked head, and a lock commit on top of it."""
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(bare))
    git(git_repo, "commit", "-q", "--allow-empty", "-m", "work")
    head = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "push", "-q", str(bare), "HEAD:refs/heads/feature/x")
    (git_repo / "pixi.lock").write_text("new\n")
    git(git_repo, "add", "pixi.lock")
    git(git_repo, "commit", "-q", "-m", "lock")
    return git_repo, bare, head


def _push(repo, bare, head):
    env = {"GH_TOKEN": TOKEN, "CLONE_URL": str(bare), "HEAD_REF": "feature/x", "HEAD_SHA": head}
    return run_script("push.sh", env=env, cwd=repo)


def test_push_slash_branch(pushed):
    repo, bare, head = pushed
    result = _push(repo, bare, head)

    assert result.returncode == 0, _combined(result)
    assert git(bare, "rev-parse", "refs/heads/feature/x") == git(repo, "rev-parse", "HEAD")
    assert TOKEN not in _combined(result)
    assert "::add-mask::" in result.stdout


def test_push_rejects_reset_branch(pushed):
    repo, bare, head = pushed
    # The author drops the checked commit after the check; a plain push
    # would fast-forward and restore it
    parent = git(repo, "rev-parse", "HEAD~2")
    git(bare, "update-ref", "refs/heads/feature/x", parent)

    result = _push(repo, bare, head)

    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert git(bare, "rev-parse", "refs/heads/feature/x") == parent


def test_push_rejects_deleted_branch(pushed):
    repo, bare, head = pushed
    git(bare, "update-ref", "-d", "refs/heads/feature/x")

    result = _push(repo, bare, head)

    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert git(bare, "for-each-ref", "refs/heads/") == ""
