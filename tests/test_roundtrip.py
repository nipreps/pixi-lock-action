import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import ROOT, read_outputs, run_script

pytestmark = pytest.mark.network

FIXTURE = ROOT / "tests" / "fixtures" / "project"


def _find_pixi() -> Path:
    candidates = [os.environ.get("PIXI_EXE"), shutil.which("pixi"), "~/.pixi/bin/pixi"]
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return Path(candidate).expanduser()
    pytest.skip("pixi not found")


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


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
    _git(git_repo, "add", "pixi.toml", "pixi.lock")
    _git(git_repo, "commit", "-q", "-m", "add project")
    with (git_repo / "pixi.toml").open("a") as f:
        f.write('zlib = "*"\n')
    _git(git_repo, "commit", "-q", "-am", "add dependency")
    return git_repo, _git(git_repo, "rev-parse", "HEAD")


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
    assert _git(repo, "rev-parse", "HEAD~1") == head
    assert _git(repo, "log", "-1", "--format=%s").startswith("[DATALAD RUNCMD]")

    result = run_script(
        "export-patch.sh",
        str(patch_dir),
        env={**env, "HEAD_SHA": head, "PR_NUMBER": "42"},
        cwd=repo,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in patch_dir.iterdir()) == ["pixi-lock.patch", "pr-number"]
