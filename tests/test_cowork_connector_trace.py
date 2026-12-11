import json
import logging
import runpy
import time
from pathlib import Path

from ucode.mcp_proxy_daemon import _log_diagnostic


DIAGNOSTICS = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/macos/diagnostics.py"
capture_connector_trace = runpy.run_path(str(DIAGNOSTICS))["capture_connector_trace"]


def test_connector_failure_artifact_keeps_correlated_metadata_without_payloads(tmp_path):
    root = tmp_path / "proxy"
    session = root / "private-runtime-key"
    session.mkdir(parents=True)
    log = session / "transport.log"
    logger = logging.Logger("connector-test")
    handler = logging.FileHandler(log)
    logger.addHandler(handler)
    now = time.time_ns() // 1_000_000
    session_id = "0123456789abcdef"
    request_id = "fedcba9876543210"
    _log_diagnostic(logger, session_id, "session_start", {}, timestamp_ms=now - 2)
    _log_diagnostic(
        logger,
        session_id,
        "request_start",
        {"request_id": request_id, "method": "POST", "body": "private prompt"},
        timestamp_ms=now,
    )
    _log_diagnostic(
        logger,
        session_id,
        "transport",
        {
            "request_id": request_id,
            "phase": "connection.connect_tcp.failed",
            "error_type": "ConnectError",
            "elapsed_ms": 35,
            "authorization": "Bearer private-token",
        },
        timestamp_ms=now,
    )
    handler.close()
    with log.open("a") as stream:
        stream.write('mcp-diagnostic {"event":{},"timestamp_ms":1}\n')
    evidence = tmp_path / "evidence"
    evidence.mkdir()

    capture_connector_trace(root, evidence, now - 1)

    artifact = (evidence / "connector-trace.json").read_text()
    result = json.loads(artifact)
    assert result["event"] == "connector_readiness_failure"
    assert result["filesObserved"] == 1
    assert [event["event"] for event in result["events"]] == ["request_start", "transport"]
    assert all(event["session_id"] == session_id for event in result["events"])
    assert all(event["request_id"] == request_id for event in result["events"])
    assert result["events"][1]["error_type"] == "ConnectError"
    assert "private" not in artifact
    assert "authorization" not in artifact
    assert "body" not in artifact


def test_connector_failure_artifact_reports_missing_transport_logs(tmp_path):
    capture_connector_trace(tmp_path / "missing", tmp_path, 0)

    result = json.loads((tmp_path / "connector-trace.json").read_text())
    assert result["filesObserved"] == 0
    assert result["events"] == []
    assert result["truncated"] is False
