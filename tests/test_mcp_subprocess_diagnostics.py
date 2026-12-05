import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tests import mcp_subprocess_diagnostics as diagnostics
from tests.mcp_subprocess_diagnostics import run_web_search_mcp


@pytest.fixture
def environment(tmp_path):
    return {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "example/project",
        "GITHUB_JOB": "e2e-shards",
        "GITHUB_SHA": "a" * 40,
        "UCODE_WEB_SEARCH_MODEL": "system.ai.test-model",
        "DATABRICKS_BEARER": "private-test-credential",
    }


def events(env):
    deadline = time.monotonic() + 3
    while True:
        try:
            rows = [
                json.loads(line)
                for line in (Path(env["RUNNER_TEMP"]) / "web-search-mcp-phases.jsonl")
                .read_text()
                .splitlines()
            ]
            if rows and rows[-1]["event"] in {"exit", "spawn_error"}:
                return rows
        except (OSError, ValueError):
            pass
        assert time.monotonic() < deadline, "Phase persistence did not finish"
        time.sleep(0.01)


def test_real_stdio_exchange_retains_results_and_private_correlated_phases(environment):
    child = (
        "import json,sys; "
        "[print(json.dumps({'id':json.loads(line)['id'],'result':'private-response'}),flush=True) "
        "for line in sys.stdin]; print('private-stderr',file=sys.stderr)"
    )
    payload = "".join(
        json.dumps({"id": ident, "secret": "private-query"}) + "\n" for ident in (1, 2, 3)
    )
    result = run_web_search_mcp(
        [sys.executable, "-c", child], input=payload, env=environment, timeout=10
    )
    assert result.returncode == 0
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == [1, 2, 3]
    assert "private-response" in result.stdout and "private-stderr" in result.stderr
    rows = events(environment)
    assert {row["event"] for row in rows} == {
        "start",
        "spawn",
        "initialize",
        "tools_list",
        "tools_call",
        "exit",
    }
    replies = [row for row in rows if row["mcp_request_id"] is not None]
    assert [row["mcp_request_id"] for row in replies] == [1, 2, 3]
    assert len({row["pid"] for row in replies}) == 1
    assert rows[-1]["exit_code"] == 0 and rows[-1]["process_alive"] is False
    assert all(
        row["run_url"] == "https://github.com/example/project/actions/runs/123/attempts/2"
        for row in rows
    )
    assert [row["elapsed_seconds"] for row in rows] == sorted(
        row["elapsed_seconds"] for row in rows
    )
    assert "private-" not in json.dumps(rows)


def test_blocked_stdin_write_keeps_deadline_partial_phase_and_cleanup(environment):
    child = (
        "import json,sys,time; sys.stdin.readline(); "
        "print(json.dumps({'id':1,'result':{}}),flush=True); time.sleep(30)"
    )
    with pytest.raises(subprocess.TimeoutExpired) as failure:
        run_web_search_mcp(
            [sys.executable, "-c", child],
            input='{"id":1}\n' + "x" * (2 * 1024 * 1024),
            env=environment,
            timeout=5,
        )
    assert json.loads(failure.value.stdout)["id"] == 1
    rows = events(environment)
    assert any(row["event"] == "initialize" for row in rows)
    assert any(row["event"] == "timeout" for row in rows)
    assert rows[-1]["event"] == "exit" and rows[-1]["process_alive"] is False


def test_stalled_persistence_cannot_change_a_successful_subprocess(environment, monkeypatch):
    entered, finished, release = threading.Event(), threading.Event(), threading.Event()
    persist = diagnostics._persist

    def stalled(env, rows):
        entered.set()
        try:
            release.wait(timeout=30)
            persist(env, rows)
        finally:
            finished.set()

    # The sink remains blocked until after the real child result has returned.
    monkeypatch.setattr(diagnostics, "_persist", stalled)
    try:
        result = run_web_search_mcp(
            [sys.executable, "-c", "import sys; sys.stdin.read(); print('{\"id\":1}')"],
            input="",
            env=environment,
            timeout=10,
        )
        assert result.returncode == 0
        assert entered.wait(timeout=10) and not finished.is_set()
    finally:
        release.set()
        assert finished.wait(timeout=10)
    assert events(environment)[-1]["exit_code"] == 0


def test_spawn_failure_preserves_the_original_error(environment):
    missing = str(Path(environment["RUNNER_TEMP"]) / "missing-web-search-executable")
    with pytest.raises(OSError):
        run_web_search_mcp([missing], input="", env=environment, timeout=10)
    assert events(environment)[-1]["event"] == "spawn_error"


def test_nonzero_exit_is_not_hidden_by_capture(environment):
    result = run_web_search_mcp(
        [sys.executable, "-c", "raise SystemExit(7)"], input="", env=environment, timeout=10
    )
    assert result.returncode == 7 and events(environment)[-1]["exit_code"] == 7


def test_early_stdin_close_keeps_the_child_exit_code_and_stderr(environment):
    child = "import sys; sys.stdin.close(); print('startup failed',file=sys.stderr); sys.exit(7)"
    result = run_web_search_mcp(
        [sys.executable, "-c", child], input="x" * (2 * 1024 * 1024), env=environment, timeout=10
    )
    assert result.returncode == 7 and "startup failed" in result.stderr
    assert any(row["event"] == "stdin_closed_early" for row in events(environment))


def test_capture_failure_does_not_change_subprocess_result(environment):
    (Path(environment["RUNNER_TEMP"]) / "web-search-mcp-phases.jsonl").mkdir()
    result = run_web_search_mcp(
        [sys.executable, "-c", "print('unchanged')"], input="", env=environment, timeout=10
    )
    assert result.returncode == 0 and result.stdout.strip() == "unchanged"


def test_capture_stays_bounded_and_discards_untrusted_metadata(environment):
    environment.update(
        GITHUB_RUN_ID="private-run",
        GITHUB_REPOSITORY="private\nrepo",
        GITHUB_JOB="private\njob",
        PYTEST_CURRENT_TEST="private\ncase",
    )
    run_web_search_mcp([sys.executable, "-c", "pass"], input="", env=environment, timeout=10)
    rows = events(environment)
    assert all(row["run_id"] is None and row["run_url"] is None for row in rows)
    assert "private" not in json.dumps(rows)
    path = Path(environment["RUNNER_TEMP"]) / "web-search-mcp-phases.jsonl"
    path.write_text("x" * 65_536)
    run_web_search_mcp([sys.executable, "-c", "pass"], input="", env=environment, timeout=10)
    assert path.stat().st_size == 65_536
