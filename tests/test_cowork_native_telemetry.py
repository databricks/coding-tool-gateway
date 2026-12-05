"""The native OTLP artifact boundary retains correlation, never native content."""

import gzip
import json
import runpy
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

SCRIPTS = Path(__file__).parents[1] / "scripts/cowork-inference"
telemetry = runpy.run_path(str(SCRIPTS / "native-telemetry.py"))
Capture = telemetry["Capture"]
SESSION = "12345678-1234-1234-1234-123456789abc"


def post(capture, body, **headers):
    request = urllib.request.Request(
        capture.endpoint + "/v1/traces",
        data=body,
        headers={"Content-Type": "application/x-protobuf", **headers},
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        return response.status


def test_real_exporter_fault_preserves_trace_correlation_without_content(tmp_path):
    capture = Capture(tmp_path, models={"system.ai.gpt-6-1-sol"}).start()
    provider = TracerProvider()
    provider.add_span_processor(
        SimpleSpanProcessor(OTLPSpanExporter(endpoint=capture.endpoint + "/v1/traces", timeout=2))
    )
    tracer = provider.get_tracer("test")
    try:
        with pytest.raises(TimeoutError, match="private-sentinel"):
            with tracer.start_as_current_span("private-sentinel-span") as span:
                span.set_attribute("session.id", SESSION)
                span.set_attribute("agent_id", "a123456789abcdef0")
                span.set_attribute("gen_ai.request.model", "system.ai.gpt-6-1-sol")
                span.set_attribute("http.response.status_code", 503)
                span.set_attribute("http.request.header.authorization", "private-sentinel-secret")
                span.set_attribute("gen_ai.prompt", "private-sentinel-prompt")
                trace_id = f"{span.get_span_context().trace_id:032x}"
                raise TimeoutError("private-sentinel-response-body")
    finally:
        provider.shutdown()
        capture.close()
    raw = capture.path.read_text()
    assert "private-sentinel" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    [record] = [row for row in rows if row["event"] == "otlp_span"]
    assert record["trace_id"] == trace_id
    assert record["session_id"] == SESSION
    assert record["child_id"] == "a123456789abcdef0"
    assert record["request_model"] == "system.ai.gpt-6-1-sol"
    assert record["status"] == 2 and record["http_status"] == 503
    assert record["start_unix_ns"] <= record["end_unix_ns"]
    assert any(row["event"] == "otlp_span_event" and row["category"] == "exception" for row in rows)
    assert rows[-1]["event"] == "capture_stopped"


def test_invalid_metadata_and_parser_errors_never_copy_native_strings(tmp_path, capsys):
    capture = Capture(tmp_path).start()
    payload = telemetry["ExportTraceServiceRequest"]()
    span = payload.resource_spans.add().scope_spans.add().spans.add()
    span.name = "private-sentinel"
    span.trace_id, span.span_id = b"\x00" * 16, b"\x00" * 8
    for key in ["session.id", "agent_id", "request_id", "model", "error.type"]:
        span.attributes.add(
            key=key
        ).value.string_value = "private-sentinel:https://credentials.invalid"
    try:
        assert (
            post(
                capture,
                payload.SerializeToString(),
                **{"Authorization": "private-sentinel"},
            )
            == 200
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            post(capture, b"\xffprivate-sentinel")
        assert error.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as error:
            post(
                capture,
                gzip.compress(b"x" * (telemetry["MAX_BODY"] + 1)),
                **{"Content-Encoding": "gzip"},
            )
        assert error.value.code == 400
    finally:
        capture.close()
    raw = capture.path.read_text()
    assert "private-sentinel" not in raw + str(capsys.readouterr())
    rows = [json.loads(line) for line in raw.splitlines()]
    record = next(row for row in rows if row["event"] == "otlp_span")
    assert record["trace_id"] is None and record["span_id"] is None
    assert record["session_id"] is None and record["child_id"] is None
    assert sum(row["event"] == "capture_rejected_payload" for row in rows) == 2


def test_artifact_is_durable_and_event_limit_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setitem(Capture.write.__globals__, "MAX_EVENTS", 4)
    capture = Capture(tmp_path)
    try:
        for _ in range(20):
            capture.write({"event": "test_control"})
        # Read while the collector is alive: app/process exit cannot lose buffered events.
        rows = [json.loads(line) for line in capture.path.read_text().splitlines()]
        assert len(rows) == 4
        assert rows[-1]["event"] == "capture_limit_reached"
    finally:
        capture.close()


def test_loopback_profile_override_restores_auth_and_original_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    policy = runpy.run_path(str(SCRIPTS / "desktop-policy.py"))
    profile, backup = tmp_path / "profile.json", tmp_path / "private.backup"
    original = b'{"inferenceCredentialHelper":"original", "otlpHeadersHelper":"private-auth-helper", "unrelated":true}\n'
    profile.write_bytes(original)
    policy["observe"](profile, backup, "http://127.0.0.1:12345")
    configured = json.loads(profile.read_text())
    assert configured["inferenceCredentialHelper"] == "original"
    assert configured["otlpTracesEnabled"] is True
    assert "otlpHeadersHelper" not in configured
    policy["restore"](profile, backup)
    assert profile.read_bytes() == original
    with pytest.raises(ValueError):
        policy["observe"](profile, backup, "https://external.invalid")
    assert not backup.exists() and profile.read_bytes() == original


def test_real_collector_process_records_logs_and_stops_without_native_content(tmp_path):
    import os
    import subprocess
    import sys
    import time

    directory = tmp_path / "artifact with spaces"
    ready = tmp_path / "private ready"
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"inferenceModels": [{"name": "system.ai.gpt-6-1-sol"}]}))
    child = subprocess.Popen(
        [
            sys.executable,
            str(SCRIPTS / "native-telemetry.py"),
            "--output",
            str(directory),
            "--ready",
            str(ready),
            "--profile",
            str(profile),
        ],
        env={**os.environ, "GITHUB_ACTIONS": "true"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), child.poll()
        payload = telemetry["ExportLogsServiceRequest"]()
        record = payload.resource_logs.add().scope_logs.add().log_records.add()
        record.time_unix_nano = time.time_ns()
        record.trace_id, record.span_id = b"\x01" * 16, b"\x02" * 8
        record.body.string_value = "private-sentinel-log-body"
        record.severity_number = 17
        item = record.attributes.add(key="session.id")
        item.value.string_value = SESSION
        request = urllib.request.Request(
            ready.read_text() + "/v1/logs",
            data=payload.SerializeToString(),
            headers={"Content-Type": "application/x-protobuf"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 200
    finally:
        ready.unlink(missing_ok=True)
        try:
            stdout, stderr = child.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            stdout, stderr = child.communicate(timeout=3)
            pytest.fail("Collector did not stop when its owner removed the ready file")
    assert child.returncode == 0, stderr
    raw = (directory / "native-telemetry.jsonl").read_text()
    assert "private-sentinel" not in raw + stdout.decode() + stderr.decode()
    rows = [json.loads(line) for line in raw.splitlines()]
    [record] = [r for r in rows if r["event"] == "otlp_log"]
    assert record["session_id"] == SESSION and record["trace_id"] == "01" * 16
    assert rows[-1]["event"] == "capture_stopped" and rows[-1]["received_logs"] == 1


def test_offered_model_allowlist_drops_valid_looking_unoffered_strings(tmp_path):
    capture = Capture(tmp_path, models={"system.ai.gpt-6-1-sol"})
    try:
        payload = telemetry["ExportTraceServiceRequest"]()
        span = payload.resource_spans.add().scope_spans.add().spans.add()
        span.attributes.add(key="model").value.string_value = "system.ai.private-sentinel"
        capture.receive(payload)
    finally:
        capture.close()
    assert "private-sentinel" not in capture.path.read_text()
    row = next(
        json.loads(line)
        for line in capture.path.read_text().splitlines()
        if json.loads(line)["event"] == "otlp_span"
    )
    assert row["request_model"] is None


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://external.invalid",
        "http://secret@127.0.0.1:1234",
        "http://:secret@127.0.0.1:1234",
        "http://127.0.0.1:1234/path",
        "http://127.0.0.1:1234?secret",
    ],
)
def test_telemetry_profile_rejects_external_or_credentialed_endpoints(
    tmp_path, monkeypatch, endpoint
):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    policy = runpy.run_path(str(SCRIPTS / "desktop-policy.py"))
    profile, backup = tmp_path / "profile.json", tmp_path / "private.backup"
    profile.write_text("{}")
    with pytest.raises(ValueError):
        policy["observe"](profile, backup, endpoint)
    assert not backup.exists() and profile.read_text() == "{}"
