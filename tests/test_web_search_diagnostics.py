"""Check the web-search timeout artifact without retaining process output."""

import json
import os
import signal
import subprocess
import sys

import pytest

from tests.web_search_diagnostics import run_exchange


def test_timeout_records_protocol_progress_without_output(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "databricks/unity-gateway")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv(
        "PYTEST_CURRENT_TEST",
        "tests/test_claude_search_provider.py::test_example[project-external] (call)",
    )
    secret = "private-output-not-for-artifacts"
    code = (
        "import json,sys,time; sys.stdin.read(); "
        f"print(json.dumps({{'jsonrpc':'2.0','id':1,'result':{secret!r}}}), flush=True); "
        f"print({secret!r}, file=sys.stderr, flush=True); time.sleep(60)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_exchange([sys.executable, "-c", code], input=secret, env=dict(os.environ), timeout=5)

    artifacts = list((tmp_path / "web-search-diagnostics").glob("*.json"))
    assert len(artifacts) == 1
    raw = artifacts[0].read_text()
    assert secret not in raw
    event = json.loads(raw)
    assert (
        event["run_url"]
        == "https://github.com/databricks/unity-gateway/actions/runs/123/attempts/2"
    )
    assert event["test"].endswith("[project-external] (call)")
    assert event["timeout"]["process_alive"] is True
    assert event["timeout"]["response_ids"] == [1]
    assert event["timeout"]["stdout_eof"] is False
    assert {e["event"] for e in event["events"]} == {"spawn", "input_closed", "response", "reaped"}


def test_timeout_distinguishes_exited_process_from_open_pipe(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    pid_file = tmp_path / "child.pid"
    code = (
        "import subprocess,sys; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'], "
        "stdout=sys.stdout, stderr=sys.stderr); "
        "Path(sys.argv[1]).write_text(str(p.pid))"
    )
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            run_exchange(
                [sys.executable, "-c", code, str(pid_file)],
                input="",
                env=dict(os.environ),
                timeout=5,
            )
        artifact = next((tmp_path / "web-search-diagnostics").glob("*.json"))
        snapshot = json.loads(artifact.read_text())["timeout"]
        assert snapshot["process_alive"] is False
        assert snapshot["exit_code"] == 0
        assert snapshot["stdout_eof"] is False
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), signal.SIGTERM)


def test_exchange_preserves_success_and_nonzero_exit():
    command = [sys.executable, "-c", "import sys; print(sys.stdin.read())"]
    result = run_exchange(command, input="hello", env=dict(os.environ), timeout=15)
    assert result.stdout == "hello\n"
    with pytest.raises(subprocess.CalledProcessError) as error:
        run_exchange(
            [sys.executable, "-c", "raise SystemExit(7)"],
            input="",
            env=dict(os.environ),
            timeout=15,
        )
    assert error.value.returncode == 7


def test_artifact_write_failure_does_not_replace_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "not-a-directory"))
    (tmp_path / "not-a-directory").write_text("fixture")
    with pytest.raises(subprocess.TimeoutExpired):
        run_exchange(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            input="",
            env=dict(os.environ),
            timeout=0.3,
        )
