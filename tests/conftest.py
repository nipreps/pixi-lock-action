"""Helpers for running the action scripts against real repositories."""

import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

# Shell xtrace of every script run by ``run_script`` goes to this file, through
# a dedicated descriptor so that stderr stays clean for assertions.
_TRACE_FD, _TRACE_PATH = tempfile.mkstemp(prefix="pixi-lock-action-trace-")

_TRACE_LINE = re.compile(r"^\++(/.+\.sh):(\d+): ")
# Case labels (``name)``) are never traced by xtrace, so they do not count.
_NOT_EXECUTABLE = re.compile(
    r"^\s*(#.*|then|else|fi|do|done|esac|;;|\{|\}|[^\s()]+\))?\s*$"
)


def run_script(
    name: str,
    *args: str,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``scripts/<name>`` with bash and return the result without raising."""
    full_env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/"),
        "SHELLOPTS": "xtrace",
        "PS4": "+${BASH_SOURCE}:${LINENO}: ",
        "BASH_XTRACEFD": str(_TRACE_FD),
    }
    if env is None or "GITHUB_OUTPUT" not in env:
        fd, output = tempfile.mkstemp(prefix="github-output-")
        os.close(fd)
        full_env["GITHUB_OUTPUT"] = output
    full_env.update(env or {})
    return subprocess.run(
        ["bash", str(SCRIPTS / name), *args],
        env=full_env,
        cwd=cwd,
        text=True,
        capture_output=True,
        pass_fds=(_TRACE_FD,),
        check=False,
    )


def git(repo: Path, *args: str) -> str:
    """Run git in ``repo`` (ignoring ``GIT_*`` variables) and return stripped stdout."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def read_outputs(path: Path) -> dict[str, str]:
    """Parse ``key=value`` lines written to ``$GITHUB_OUTPUT``."""
    outputs = {}
    for line in Path(path).read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep:
            outputs[key] = value
    return outputs


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """An initialized repository with user config and one commit."""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test User")
    git("config", "user.email", "test@example.com")
    git("config", "commit.gpgsign", "false")
    (repo / "README").write_text("fixture\n")
    git("add", "README")
    git("commit", "-q", "-m", "initial")
    return repo


def _executable_lines(script: Path) -> set[int]:
    return {
        number
        for number, line in enumerate(script.read_text().splitlines(), start=1)
        if not _NOT_EXECUTABLE.match(line)
    }


def pytest_terminal_summary(terminalreporter) -> None:
    """Report xtrace line coverage of ``scripts/*.sh`` (informational only)."""
    os.close(_TRACE_FD)
    try:
        trace = Path(_TRACE_PATH).read_text(errors="replace")
    finally:
        Path(_TRACE_PATH).unlink(missing_ok=True)
    seen: dict[str, set[int]] = {}
    for line in trace.splitlines():
        match = _TRACE_LINE.match(line)
        if match:
            seen.setdefault(match.group(1), set()).add(int(match.group(2)))

    terminalreporter.section("script coverage (xtrace)")
    for script in sorted(SCRIPTS.glob("*.sh")):
        lines = _executable_lines(script)
        hit = lines & seen.get(str(script), set())
        missing = ",".join(map(str, sorted(lines - hit)))
        terminalreporter.write_line(
            f"scripts/{script.name}: {len(hit)}/{len(lines)} missing: {missing or '-'}"
        )
