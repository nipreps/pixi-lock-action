import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from conftest import ROOT, git, read_outputs, run_script

pytestmark = pytest.mark.network

FIXTURE = ROOT / "tests" / "fixtures" / "project"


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


def _push_side(repo: Path, head: str, patch_dir: Path, pixi_env: dict[str, str]) -> None:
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
        env={"HEAD_SHA": head, "BOT_NAME": "Bot", "BOT_EMAIL": "bot@example.com"},
        cwd=fresh,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(fresh, "rev-parse", "HEAD~1") == head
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
