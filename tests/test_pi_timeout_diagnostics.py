import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.pi_timeout_diagnostics import run_pi


@pytest.mark.parametrize("outcome", ["success", "timeout"])
def test_pi_lifecycle_is_retained_without_output_or_secrets(tmp_path, monkeypatch, outcome):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_RUN_ID", "12345")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setenv("GITHUB_JOB", "e2e-shards")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "databricks/unity-gateway")
    monkeypatch.setenv("UG_CI_PI_VERSION", "1.8.0")
    env = {
        **os.environ,
        "DATABRICKS_BEARER": "private-token",
        "AI_GATEWAY_REQUEST_TAGS": json.dumps({"ug_ci_case": "a" * 24}),
    }
    command = [
        sys.executable,
        "-c",
        "import time; print('private output', flush=True); time.sleep(30)",
    ]
    if outcome == "success":
        command = [sys.executable, "-c", "print('private output')"]
        result = run_pi(command, env, 2, "gemini", "system.ai.gemini-4-argon")
        assert result.returncode == 0 and "private output" in result.stdout
    else:
        with pytest.raises(subprocess.TimeoutExpired):
            run_pi(command, env, 0.2, "gemini", "system.ai.gemini-4-argon")
    artifact = tmp_path / "pi-launch-diagnostics.jsonl"
    text = artifact.read_text()
    events = [json.loads(line) for line in text.splitlines()]
    assert [event["event"] for event in events] == (
        ["spawn", "exit"] if outcome == "success" else ["spawn", "timeout", "exit"]
    )
    assert all(event["case_id"] == "a" * 24 and event["run_id"] == "12345" for event in events)
    assert all(
        event["run_url"]
        == "https://github.com/databricks/unity-gateway/actions/runs/12345/attempts/2"
        for event in events
    )
    assert all(event["pi_version"] == "1.8.0" and event["job"] == "e2e-shards" for event in events)
    assert all(event["request_id"] is None and event["dispatch"] is None for event in events)
    if outcome == "timeout":
        assert events[1]["process_alive"] is True
    assert "private" not in text


def test_slow_diagnostics_do_not_extend_process_timeout(tmp_path, monkeypatch):
    import time

    import tests.pi_timeout_diagnostics as diagnostics

    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    original_record = diagnostics._record

    def slow_record(env, event, *args, **kwargs):
        if event == "spawn":
            time.sleep(0.3)
        return original_record(env, event, *args, **kwargs)

    monkeypatch.setattr(diagnostics, "_record", slow_record)
    with pytest.raises(subprocess.TimeoutExpired):
        run_pi(
            [sys.executable, "-c", "import time; time.sleep(0.15)"],
            dict(os.environ),
            0.1,
            "gemini",
            "model",
        )


def test_pi_e2e_timeout_keeps_redacted_partial_output_and_artifact(tmp_path, monkeypatch, capsys):
    from tests.test_e2e import _run_agent

    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    env = {**os.environ, "DATABRICKS_BEARER": "private-token"}
    command = [
        sys.executable,
        "-c",
        "import time; print('private-token', flush=True); time.sleep(30)",
    ]
    with pytest.raises(subprocess.TimeoutExpired):
        _run_agent(command, env=env, timeout=0.2, pi_case=("gemini", "system.ai.gemini-4-argon"))
    assert "private-token" not in capsys.readouterr().err
    assert (tmp_path / "pi-launch-diagnostics.jsonl").is_file()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process cleanup")
def test_pi_timeout_distinguishes_exited_parent_from_held_pipe(tmp_path, monkeypatch):
    import signal

    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    child_pid = tmp_path / "descendant-pid"
    script = (
        "import pathlib, subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n"
    )
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            run_pi([sys.executable, "-c", script], dict(os.environ), 1, "gemini", "model")
        events = [
            json.loads(line)
            for line in (tmp_path / "pi-launch-diagnostics.jsonl").read_text().splitlines()
        ]
        timeout = next(event for event in events if event["event"] == "timeout")
        assert timeout["process_alive"] is False and timeout["exit_code"] == 0
    finally:
        if child_pid.exists():
            try:
                os.kill(int(child_pid.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.parametrize("outcome", ["success", "timeout"])
def test_pi_diagnostics_write_failure_preserves_result(tmp_path, monkeypatch, outcome):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    (tmp_path / "pi-launch-diagnostics.jsonl").mkdir()
    if outcome == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            run_pi(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                dict(os.environ),
                0.2,
                "gemini",
                "model",
            )
    else:
        result = run_pi(
            [sys.executable, "-c", "print('ok')"], dict(os.environ), 2, "gemini", "model"
        )
        assert result.returncode == 0 and result.stdout.strip() == "ok"


def test_pi_spawn_failure_retains_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(OSError):
        run_pi([str(tmp_path / "missing")], dict(os.environ), 1, "gemini", "model")
    events = [
        json.loads(line)
        for line in (tmp_path / "pi-launch-diagnostics.jsonl").read_text().splitlines()
    ]
    assert [event["event"] for event in events] == ["spawn_error"]
    assert events[0]["pid"] is None and events[0]["process_alive"] is None


def test_pi_ci_upload_keeps_the_diagnostic_artifact_on_failure():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text()
    step = workflow.split("      - name: Upload Pi launch diagnostics\n", 1)[1].split(
        "      - name: ", 1
    )[0]
    assert "always() && matrix.group == 'pi'" in step
    assert "continue-on-error: true" in step
    assert "runner.temp }}/pi-launch-diagnostics.jsonl" in step


def test_pi_diagnostics_discard_untrusted_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    env = {
        **os.environ,
        "AI_GATEWAY_REQUEST_TAGS": json.dumps({"ug_ci_case": "private-token"}),
        "GITHUB_RUN_ID": "private-token",
        "GITHUB_JOB": "private-token",
        "GITHUB_SHA": "private-token",
        "UG_CI_PI_VERSION": "private-token",
    }
    run_pi([sys.executable, "-c", "print('ok')"], env, 2, "private-token", "private-token")
    text = (tmp_path / "pi-launch-diagnostics.jsonl").read_text()
    assert "private-token" not in text
    for line in text.splitlines():
        event = json.loads(line)
        assert all(
            event[key] is None
            for key in ("case_id", "family", "model", "run_id", "job", "github_sha", "pi_version")
        )
