import os
import subprocess
from pathlib import Path

import pytest

from conftest import read_outputs, run_script

HEAD_SHA_ERROR = "changed nothing; re-run"


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_manifest_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    result = run_script("manifest.sh", cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout.strip() == "pyproject.toml"


def test_manifest_prefers_pixi_toml(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "pixi.toml").write_text("")
    result = run_script("manifest.sh", cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout.strip() == "pixi.toml"


def test_manifest_missing(tmp_path):
    result = run_script("manifest.sh", cwd=tmp_path)
    assert result.returncode == 1
    assert "::error::" in result.stdout


def _lock_commit(repo: Path) -> None:
    (repo / "pixi.lock").write_text("old\n")
    git(repo, "add", "pixi.lock")
    git(repo, "commit", "-q", "-m", "add lock")


def test_export_patch(git_repo, tmp_path):
    _lock_commit(git_repo)
    head = git(git_repo, "rev-parse", "HEAD")
    (git_repo / "pixi.lock").write_text("new\n")
    git(git_repo, "commit", "-q", "-am", "[DATALAD RUNCMD] pixi lock")
    out = tmp_path / "out"

    result = run_script(
        "export-patch.sh",
        str(out),
        env={"HEAD_SHA": head, "PR_NUMBER": "123"},
        cwd=git_repo,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in out.iterdir()) == ["pixi-lock.patch", "pr-number"]
    assert (out / "pr-number").read_text() == "123\n"
    git(git_repo, "checkout", "-q", head)
    git(git_repo, "apply", "--check", str(out / "pixi-lock.patch"))


def test_export_no_change(git_repo, tmp_path):
    _lock_commit(git_repo)
    head = git(git_repo, "rev-parse", "HEAD")
    out = tmp_path / "out"

    result = run_script(
        "export-patch.sh",
        str(out),
        env={"HEAD_SHA": head, "PR_NUMBER": "123"},
        cwd=git_repo,
    )

    assert result.returncode == 1
    assert HEAD_SHA_ERROR in result.stdout
    assert not out.exists() or not any(out.iterdir())


def _fake_pixi(tmp_path: Path, exit_code: int) -> Path:
    fake = tmp_path / f"pixi-{exit_code}"
    fake.write_text(f"#!/bin/sh\necho changed > pixi.lock\nexit {exit_code}\n")
    fake.chmod(0o755)
    return fake


def test_lock_check_restores_tree(git_repo, tmp_path):
    _lock_commit(git_repo)
    for exit_code, stale in [(1, "true"), (0, "false")]:
        output = tmp_path / f"output-{exit_code}"
        output.touch()
        result = run_script(
            "lock-check.sh",
            env={"PIXI": str(_fake_pixi(tmp_path, exit_code)), "GITHUB_OUTPUT": str(output)},
            cwd=git_repo,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert read_outputs(output) == {"stale": stale}
        assert git(git_repo, "status", "--porcelain") == ""


def _update_repo(repo: Path) -> None:
    (repo / "pixi.toml").write_text("")
    _lock_commit(repo)
    git(repo, "add", "pixi.toml")
    git(repo, "commit", "-q", "-m", "add manifest")


def _logging_pixi(tmp_path: Path, commit: bool) -> tuple[Path, Path]:
    """A fake pixi that logs its arguments and, if asked, commits a new lock."""
    log = tmp_path / "pixi.log"
    fake = tmp_path / "pixi"
    body = 'git commit -q -am "[DATALAD RUNCMD]"' if commit else ""
    fake.write_text(
        f'#!/bin/sh\necho "$@" >> {log}\n'
        f"{'echo new > pixi.lock' if commit else ''}\n{body}\n"
    )
    fake.chmod(0o755)
    return fake, log


def _update_env(fake: Path, output: Path, update: str) -> dict[str, str]:
    return {
        "PIXI": str(fake),
        "GITHUB_OUTPUT": str(output),
        "BOT_NAME": "Bot",
        "BOT_EMAIL": "bot@example.com",
        "UPDATE": update,
    }


@pytest.mark.parametrize(
    ("update", "command"),
    [
        ("", "pixi lock"),
        ("\n  nireports\n niworkflows  \n", "pixi update nireports niworkflows"),
    ],
)
def test_update_lock_command(git_repo, tmp_path, update, command):
    _update_repo(git_repo)
    fake, log = _logging_pixi(tmp_path, commit=False)
    output = tmp_path / "output"
    output.touch()

    result = run_script(
        "update-lock.sh", env=_update_env(fake, output, update), cwd=git_repo
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert log.read_text().splitlines() == [
        f"exec datalad run -i pixi.lock -i pixi.toml -o pixi.lock -- {command}"
    ]
    assert read_outputs(output) == {"command": command, "committed": "false"}


def test_update_lock_committed(git_repo, tmp_path):
    _update_repo(git_repo)
    fake, _ = _logging_pixi(tmp_path, commit=True)
    output = tmp_path / "output"
    output.touch()

    result = run_script(
        "update-lock.sh", env=_update_env(fake, output, "nireports"), cwd=git_repo
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert read_outputs(output)["committed"] == "true"


@pytest.mark.parametrize("name", ["--frozen", "-e", "a;b", "$(id)", "a/b"])
def test_update_lock_rejects_names(git_repo, tmp_path, name):
    _update_repo(git_repo)
    head = git(git_repo, "rev-parse", "HEAD")
    fake, log = _logging_pixi(tmp_path, commit=True)
    output = tmp_path / "output"
    output.touch()

    result = run_script(
        "update-lock.sh",
        env=_update_env(fake, output, f"nireports {name}"),
        cwd=git_repo,
    )

    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "update" in result.stdout
    assert name not in result.stdout + result.stderr
    assert not log.exists()
    assert git(git_repo, "rev-parse", "HEAD") == head


def test_update_lock_rejects_blank(git_repo, tmp_path):
    _update_repo(git_repo)
    head = git(git_repo, "rev-parse", "HEAD")
    fake, log = _logging_pixi(tmp_path, commit=True)

    result = run_script(
        "update-lock.sh", env=_update_env(fake, tmp_path / "out", " \n"), cwd=git_repo
    )

    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "update" in result.stdout
    assert not log.exists()
    assert git(git_repo, "rev-parse", "HEAD") == head
