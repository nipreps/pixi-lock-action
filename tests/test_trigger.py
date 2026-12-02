from conftest import run_script


def test_check_accepts_pull_request():
    result = run_script("check-trigger.sh", "check", env={"GITHUB_EVENT_NAME": "pull_request"})
    assert result.returncode == 0


def test_check_rejects_pull_request_target():
    result = run_script(
        "check-trigger.sh", "check", env={"GITHUB_EVENT_NAME": "pull_request_target"}
    )
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "on: pull_request" in result.stdout


def test_push_accepts_workflow_run_from_pull_request():
    result = run_script(
        "check-trigger.sh",
        "push",
        env={"GITHUB_EVENT_NAME": "workflow_run", "RUN_EVENT": "pull_request"},
    )
    assert result.returncode == 0


def test_push_rejects_run_from_push():
    result = run_script(
        "check-trigger.sh",
        "push",
        env={"GITHUB_EVENT_NAME": "workflow_run", "RUN_EVENT": "push"},
    )
    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_push_rejects_pull_request_event():
    result = run_script(
        "check-trigger.sh",
        "push",
        env={"GITHUB_EVENT_NAME": "pull_request", "RUN_EVENT": "pull_request"},
    )
    assert result.returncode == 1


def test_unknown_mode():
    result = run_script("check-trigger.sh", "nope", env={"GITHUB_EVENT_NAME": "pull_request"})
    assert result.returncode == 2
