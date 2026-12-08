import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from conftest import ROOT, git, read_outputs, run_script

pytestmark = pytest.mark.network

FIXTURE = ROOT / "tests" / "fixtures" / "project"
GIT_DEP_FIXTURE = ROOT / "tests" / "fixtures" / "git-dependency"


def _find_pixi() -> Path:
    candidates = [os.environ.get("PIXI_EXE"), shutil.which("pixi"), "~/.pixi/bin/pixi"]
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return Path(candidate).expanduser()
    pytest.skip("pixi not found")


@pytest.fixture
def pixi_env() -> dict[str, str]:
    """Environment for scripts that call pixi, directly or through datalad."""
    pixi = _find_pixi()
    return {"PIXI": str(pixi), "PATH": f"{pixi.parent}{os.pathsep}{os.environ['PATH']}"}


@pytest.fixture
def stale_repo(git_repo: Path, pixi_env: dict[str, str]) -> tuple[Path, str]:
    """A repository whose manifest changed after its lock was committed.

    Returns the repository and the SHA of its head commit.
    """
    shutil.copy(FIXTURE / "pixi.toml", git_repo / "pixi.toml")
    subprocess.run([pixi_env["PIXI"], "lock"], cwd=git_repo, check=True, capture_output=True)
    git(git_repo, "add", "pixi.toml", "pixi.lock")
    git(git_repo, "commit", "-q", "-m", "add project")
    with (git_repo / "pixi.toml").open("a") as f:
        f.write('zlib = "*"\n')
    git(git_repo, "commit", "-q", "-am", "add dependency")
    return git_repo, git(git_repo, "rev-parse", "HEAD")


@pytest.fixture
def git_dep_repo(git_repo: Path, pixi_env: dict[str, str]) -> tuple[Path, str]:
    """A repository with a git PyPI dependency and a current lock.

    Returns the repository and the SHA of its head commit.
    """
    shutil.copy(GIT_DEP_FIXTURE / "pixi.toml", git_repo / "pixi.toml")
    subprocess.run([pixi_env["PIXI"], "lock"], cwd=git_repo, check=True, capture_output=True)
    # A CI checkout is fresh: .pixi/ must not exist before update-lock.sh runs pixi.
    shutil.rmtree(git_repo / ".pixi", ignore_errors=True)
    git(git_repo, "add", "pixi.toml", "pixi.lock")
    git(git_repo, "commit", "-q", "-m", "add project")
    return git_repo, git(git_repo, "rev-parse", "HEAD")


@pytest.fixture
def patch_dir(tmp_path: Path) -> Path:
    """Directory the check side exports its artifact into."""
    return tmp_path / "pixi-lock"


def test_check_side_roundtrip(stale_repo, pixi_env, patch_dir):
    repo, head = stale_repo
    output = patch_dir.parent / "github-output"
    output.touch()
    env = {**pixi_env, "GITHUB_OUTPUT": str(output)}

    result = run_script("lock-check.sh", env=env, cwd=repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert read_outputs(output) == {"stale": "true"}

    result = run_script(
        "update-lock.sh",
        env={**env, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com"},
        cwd=repo,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(repo, "rev-parse", "HEAD~1") == head
    assert git(repo, "log", "-1", "--format=%s").startswith("[DATALAD RUNCMD]")

    result = run_script(
        "export-patch.sh",
        str(patch_dir),
        env={**env, "HEAD_SHA": head, "PR_NUMBER": "42"},
        cwd=repo,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in patch_dir.iterdir()) == ["pixi-lock.patch", "pr-number"]
    _push_side(repo, head, patch_dir, pixi_env)


def _push_side(
    repo: Path, head: str, patch_dir: Path, pixi_env: dict[str, str], update: str = ""
) -> None:
    """Validate the exported artifact, apply it to a fresh clone, and check the lock."""
    artifact = patch_dir.parent / "pixi-lock.zip"
    with zipfile.ZipFile(artifact, "w") as z:
        for name in ("pixi-lock.patch", "pr-number"):
            z.write(patch_dir / name, name)
    patch = patch_dir.parent / "validated.patch"
    output = patch_dir.parent / "validate-output"
    output.touch()
    result = run_script(
        "validate-artifact.sh",
        str(artifact),
        str(patch),
        env={"GITHUB_OUTPUT": str(output)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert read_outputs(output) == {"pr_number": "42"}

    fresh = patch_dir.parent / "fresh"
    git(patch_dir.parent, "clone", "-q", str(repo), str(fresh))
    git(fresh, "checkout", "-q", head)
    git(fresh, "config", "commit.gpgsign", "false")  # the sandbox's global config signs
    result = run_script(
        "apply-patch.sh",
        str(patch),
        env={
            "HEAD_SHA": head,
            "BOT_NAME": "Bot",
            "BOT_EMAIL": "bot@example.com",
            "UPDATE": update,
        },
        cwd=fresh,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(fresh, "rev-parse", "HEAD~1") == head
    subject = git(fresh, "log", "-1", "--format=%s")
    if update:
        assert subject == "Update pixi.lock"
    else:
        assert subject.startswith("[DATALAD RUNCMD]")
    assert git(fresh, "log", "-1", "--format=%an <%ae>") == "Bot <bot@example.com>"
    check = subprocess.run(
        [pixi_env["PIXI"], "lock", "--check"], cwd=fresh, capture_output=True, text=True
    )
    assert check.returncode == 0, check.stdout + check.stderr


def test_binary_attribute_roundtrip(stale_repo, pixi_env, patch_dir):
    repo, _ = stale_repo
    (repo / ".gitattributes").write_text("pixi.lock binary\n")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "-m", "mark lock binary")
    head = git(repo, "rev-parse", "HEAD")
    env = {**pixi_env, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com"}

    for script, extra in (
        ("update-lock.sh", {}),
        ("export-patch.sh", {"HEAD_SHA": head, "PR_NUMBER": "42"}),
    ):
        args = [str(patch_dir)] if script == "export-patch.sh" else []
        result = run_script(script, *args, env={**env, **extra}, cwd=repo)
        assert result.returncode == 0, result.stdout + result.stderr

    _push_side(repo, head, patch_dir, pixi_env)


def test_git_dependency_roundtrip(git_dep_repo, pixi_env, patch_dir):
    repo, _ = git_dep_repo
    manifest = repo / "pixi.toml"
    manifest.write_text(
        manifest.read_text().replace('python = "3.13.*"\n', 'python = "3.13.*"\nzlib = "*"\n')
    )
    git(repo, "commit", "-q", "-am", "add zlib")
    head = git(repo, "rev-parse", "HEAD")
    env = {**pixi_env, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com"}
    # pixi only creates .pixi/ for a git dependency when its cache is cold, as on a CI runner.
    cold = {**env, "PIXI_CACHE_DIR": str(patch_dir.parent / "pixi-cache")}

    result = run_script("update-lock.sh", env=cold, cwd=repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(repo, "diff", "--name-only", "HEAD~1", "HEAD") == "pixi.lock"
    assert git(repo, "status", "--porcelain") == ""

    result = run_script(
        "export-patch.sh",
        str(patch_dir),
        env={**env, "HEAD_SHA": head, "PR_NUMBER": "42"},
        cwd=repo,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    _push_side(repo, head, patch_dir, pixi_env)


def test_update_roundtrip(git_dep_repo, pixi_env, patch_dir):
    repo, _ = git_dep_repo
    lock = repo / "pixi.lock"
    pattern = re.compile(r"acres\.git\?branch=main#([0-9a-f]{40})")
    current = pattern.search(lock.read_text()).group(1)
    lock.write_text(lock.read_text().replace(current, "e380848454ea9b1b0dbaa038d9bf2797e7a1cd03"))
    git(repo, "commit", "-q", "-am", "pin acres to an older commit")
    head = git(repo, "rev-parse", "HEAD")
    output = patch_dir.parent / "github-output"
    output.touch()
    env = {**pixi_env, "GITHUB_OUTPUT": str(output)}

    result = run_script(
        "update-lock.sh",
        env={**env, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com", "UPDATE": "acres"},
        cwd=repo,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert read_outputs(output) == {"command": "pixi update acres", "committed": "true"}
    assert "e380848454ea9b1b0dbaa038d9bf2797e7a1cd03" not in lock.read_text()
    assert git(repo, "diff", "--name-only", "HEAD~1", "HEAD") == "pixi.lock"

    result = run_script(
        "export-patch.sh",
        str(patch_dir),
        env={**env, "HEAD_SHA": head, "PR_NUMBER": "42"},
        cwd=repo,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    _push_side(repo, head, patch_dir, pixi_env, update="acres")


def test_update_not_a_dependency(stale_repo, pixi_env):
    repo, head = stale_repo

    result = run_script(
        "update-lock.sh",
        env={**pixi_env, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com", "UPDATE": "nosuchpkg"},
        cwd=repo,
    )

    assert result.returncode != 0
    assert "could not find a package named 'nosuchpkg'" in result.stdout + result.stderr
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "rev-parse", "HEAD") == head
