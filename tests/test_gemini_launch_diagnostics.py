"""Gemini launch telemetry is bounded, private and preserves process outcomes."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests import gemini_launch_diagnostics
from tests.gemini_launch_diagnostics import _events, run_with_diagnostics

CASE = "1234567890abcdef12345678"
MODEL = "system.ai.gemini-4-carbon"


def _run(cmd, *, env, timeout):
    return subprocess.run(cmd, env=env, timeout=timeout, capture_output=True, text=True)


def test_timeout_retains_correlated_events_without_payloads(tmp_path, monkeypatch):
    monkeypatch.setenv("UG_GEMINI_DIAGNOSTICS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    script = """
import json, os, time, urllib.request

def record(**attrs):
    return {"attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]}
records = [
    record(**{"event.name": "gemini_cli.config", "event.timestamp": "2026-12-05T10:00:00Z", "session.id": "session-secret"}),
    record(**{"event.name": "gemini_cli.api_request", "event.timestamp": "2026-12-05T10:00:01Z", "session.id": "session-secret", "prompt_id": "prompt-secret", "request_text": "raw prompt secret"}),
    record(**{"event.name": "ignored", "error.message": "raw error secret"}),
]
payload = {"resourceLogs": [{"scopeLogs": [{"logRecords": records}]}]}
req = urllib.request.Request(os.environ['GEMINI_TELEMETRY_OTLP_ENDPOINT'] + '/v1/logs', data=json.dumps(payload).encode(), headers={'Content-Type':'application/json'})
with urllib.request.urlopen(req, timeout=2): pass
time.sleep(10)
"""
    with pytest.raises(subprocess.TimeoutExpired):
        run_with_diagnostics(_run, [sys.executable, "-c", script], {}, 1, CASE, MODEL)
    artifact = tmp_path / "artifacts" / f"{CASE}.json"
    text = artifact.read_text()
    data = json.loads(text)
    assert data["outcome"] == "timeout"
    assert data["case_id"] == CASE and data["model"] == MODEL
    assert data["run_id"] == "123" and data["run_attempt"] == "2"
    assert data["native_capture"] == "received"
    assert [event["event"] for event in data["native_events"]] == [
        "gemini_cli.config",
        "gemini_cli.api_request",
    ]
    assert (
        data["native_events"][0]["session_id_sha256"]
        == data["native_events"][1]["session_id_sha256"]
    )
    assert data["native_events"][1]["prompt_id_sha256"]
    assert data["first_response"] is None and data["request_id"] is None
    for secret in ("session-secret", "prompt-secret", "raw prompt secret", "raw error secret"):
        assert secret not in text


def test_completed_process_and_missing_export_are_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("UG_GEMINI_DIAGNOSTICS_DIR", str(tmp_path))
    result = run_with_diagnostics(
        _run, [sys.executable, "-c", "raise SystemExit(7)"], {}, 10, CASE, MODEL
    )
    assert result.returncode == 7
    data = json.loads((tmp_path / f"{CASE}.json").read_text())
    assert data["outcome"] == "exited" and data["returncode"] == 7
    assert data["native_capture"] == "unavailable" and data["native_events"] == []


def test_diagnostics_disabled_preserves_environment(monkeypatch):
    monkeypatch.delenv("UG_GEMINI_DIAGNOSTICS_DIR", raising=False)
    env = {"EXISTING": "value"}
    seen = []

    def run(cmd, *, env, timeout):
        seen.append((cmd, env, timeout))
        return "result"

    assert run_with_diagnostics(run, ["cmd"], env, 3, CASE, MODEL) == "result"
    assert seen == [(["cmd"], env, 3)]


def test_collector_setup_failure_does_not_retry_the_process(tmp_path, monkeypatch):
    monkeypatch.setenv("UG_GEMINI_DIAGNOSTICS_DIR", str(tmp_path))

    def unavailable():
        raise OSError("listener unavailable")

    monkeypatch.setattr(gemini_launch_diagnostics, "_Collector", unavailable)
    calls = []

    def run(cmd, *, env, timeout):
        calls.append((cmd, env, timeout))
        return "result"

    assert run_with_diagnostics(run, ["cmd"], {}, 3, CASE, MODEL) == "result"
    assert calls == [(["cmd"], {}, 3)]


def test_artifact_write_failure_does_not_replace_timeout(tmp_path, monkeypatch):
    destination = tmp_path / "not-a-directory"
    destination.write_text("x")
    monkeypatch.setenv("UG_GEMINI_DIAGNOSTICS_DIR", str(destination))
    with pytest.raises(subprocess.TimeoutExpired):
        run_with_diagnostics(
            _run, [sys.executable, "-c", "import time; time.sleep(10)"], {}, 1, CASE, MODEL
        )


def test_native_events_are_bounded_and_ignored_payloads_are_discarded():
    event = {
        "attributes": [
            {"key": "event.name", "value": {"stringValue": "gemini_cli.api_request"}},
            {"key": "request_text", "value": {"stringValue": "secret"}},
        ]
    }
    payload = {"resourceLogs": [{"scopeLogs": [{"logRecords": [event] * 101}]}]}
    events = _events(payload)
    assert len(events) == 100 and "secret" not in json.dumps(events)


def test_workflow_uploads_sanitized_artifacts_after_failed_gemini_tests():
    source = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text()
    shard = source.split("\n  e2e-shards:\n", 1)[1].split("\n  e2e:\n", 1)[0]
    assert "UG_GEMINI_DIAGNOSTICS_DIR: ${{ runner.temp }}/gemini-launch-diagnostics" in shard
    upload = shard.split("- name: Upload Gemini launch diagnostics", 1)[1].split(
        "\n      - name:", 1
    )[0]
    assert "matrix.group == 'gemini' && !cancelled()" in upload
    assert "continue-on-error: true" in upload
    assert "${{ runner.temp }}/gemini-launch-diagnostics/*.json" in upload
