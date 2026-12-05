"""Model-list validation against a loopback Smart Router, through the real HTTP transport."""

from __future__ import annotations

import json
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest

from tests import tls_ca
from ucode import databricks
from ucode.constants import AGENT_CODEX, ROUTER_HARNESS_CLAUDE_CODE
from ucode.smart_routing import route_validation as validation
from ucode.smart_routing.session_env import (
    validation_result_path,
)
from ucode.workspace import activate

UNREACHABLE = "unreachable"
UNEXPECTED_EXCEPTION = "unexpected-exception"


class _Router:
    status = 200
    body = b'{"is_supported": true}'
    pace = 0
    header_delay = 0
    url = None
    closed_url = None

    def __init__(self):
        self.requests = []
        self.answered = threading.Event()


def _handler(router):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            router.requests.append((self.path, self.headers))
            time.sleep(router.header_delay)
            self.send_response(router.status)
            self.send_header("Content-Length", str(len(router.body)))
            self.send_header("x-request-id", "test-request-id")
            self.end_headers()
            for byte in router.body:
                self.wfile.write(bytes([byte]))
                time.sleep(router.pace)
            router.answered.set()

        def log_message(self, *args):
            pass

    return Handler


def _closed_url():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{listener.getsockname()[1]}"


@pytest.fixture
def router():
    state = _Router()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    state.closed_url = _closed_url()
    yield state
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture(autouse=True)
def real_transport(monkeypatch):
    """Replaces conftest's stub so the check sends its request over the loopback socket."""
    for name in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(validation, "_http_post_json", databricks._http_post_json)


def _wait_for_result(path):
    deadline = time.monotonic() + 3
    last_error = None
    while time.monotonic() < deadline:
        try:
            return json.loads(path.read_text())
        except (FileNotFoundError, PermissionError) as error:
            # Windows can briefly deny a reader while the worker atomically replaces the file.
            last_error = error
        time.sleep(0.01)
    pytest.fail(f"validation worker result could not be read: {last_error}")


def _run_check(workspace, tmp_path, available_harness=ROUTER_HARNESS_CLAUDE_CODE):
    controls = tmp_path / "env.json"
    controls.write_text("{}")
    verdict = validation.start(
        workspace,
        "test-token",
        [("custom.model", "claude")],
        router_name="stable",
        session_controls=controls,
        available_harness=available_harness,
    )
    verdict.result(timeout=10)
    return controls, _wait_for_result(validation_result_path(controls))


def test_request_uses_existing_http_auth_and_workspace_selection(tmp_path, router):
    activate(router.url, "111")
    controls = tmp_path / "env.json"
    verdict = validation.start(
        f"{router.url}?w=111",
        "test-token",
        [("original.model", "claude")],
        router_name="stable",
        session_controls=controls,
        provider="main.default.mps",
    )
    verdict.result(timeout=10)
    assert _wait_for_result(validation_result_path(controls)) == {"routing_disabled": False}
    [(path, headers)] = router.requests
    assert path == "/ai-gateway/routing/v1/routes:validate"
    assert headers["Authorization"] == "Bearer test-token"
    assert headers["X-Databricks-Workspace-Id"] == "111"
    assert headers["X-Databricks-Org-Id"] == "111"
    assert headers["Databricks-model-provider-service"] == "main.default.mps"


def test_router_verdict_keeps_untrusted_reason_separate_from_diagnostics():
    reason = "network error: timed out; diagnostics: synthetic-secret"
    result = validation._verdict(
        None, reason, "stable", time.monotonic(), "codex", diagnostics="connect_dns_tcp=42ms"
    )
    assert result["validation_failure_reason"] == "Smart Router didn't respond in time"
    assert result["validation_diagnostics"] == "connect_dns_tcp=42ms"
    assert "synthetic-secret" not in json.dumps(result)


def test_http_error_with_timeout_text_does_not_become_a_timeout_diagnostic():
    result = validation._verdict(
        None,
        "HTTP 504: upstream timed out",
        "stable",
        time.monotonic(),
        "codex",
        diagnostics="connect_dns_tcp=42ms",
    )
    assert result["validation_failure_reason"] == "Smart Router returned an error (HTTP 504)"
    assert "validation_diagnostics" not in result


def test_timeout_diagnostics_exclude_untrusted_reason_text():
    reason = (
        "network error: timed out; diagnostics: synthetic-secret; diagnostics: connect_dns_tcp=42ms"
    )
    result = validation._verdict(None, reason, "stable", time.monotonic(), "codex")
    assert result["validation_failure_reason"] == "Smart Router didn't respond in time"
    assert "validation_diagnostics" not in result
    assert "synthetic-secret" not in json.dumps(result)
    plain = validation._verdict(
        None, "network error: timed out", "stable", time.monotonic(), "codex"
    )
    assert "validation_diagnostics" not in plain


@pytest.mark.parametrize("disable_pool", [True, False], ids=["urllib", "httpcore"])
def test_network_trace_records_https_transport(tmp_path, disable_pool):
    ca = tmp_path / "ca"
    tls_ca.write_ca(ca)
    certificate = tmp_path / "localhost.pem"
    tls_ca.write_localhost_certificate(ca, certificate)
    router = _Router()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    script = """
import json, sys
from ucode import databricks
from ucode.smart_routing.route_validation import _NetworkTimings
trace = _NetworkTimings()
token = databricks._HTTP_TRACE.set(trace.trace)
try:
    payload, reason = databricks._http_post_json(sys.argv[1], 'test-token', {}, timeout=4)
finally:
    databricks._HTTP_TRACE.reset(token)
print(json.dumps({'payload': payload, 'reason': reason, 'summary': trace.summary()}))
"""
    with ThreadingHTTPServer(("127.0.0.1", 0), _handler(router)) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            env = {
                **os.environ,
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
                "UG_NO_POOLED_HTTP": "1" if disable_pool else "0",
                "SSL_CERT_FILE": str(ca / tls_ca.CA_CERTIFICATE),
                "NO_PROXY": "localhost,127.0.0.1",
                "HTTP_PROXY": "",
                "HTTPS_PROXY": "",
                "http_proxy": "",
                "https_proxy": "",
            }
            env.pop("UG_TLS_TRUST_STORE", None)
            result = subprocess.run(
                [sys.executable, "-c", script, f"https://127.0.0.1:{server.server_port}/validate"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
        finally:
            server.shutdown()
            worker.join(timeout=2)
    output = json.loads(result.stdout)
    assert output["payload"] == {"is_supported": True} and output["reason"] is None
    summary = output["summary"]
    if disable_pool:
        assert "transport=urllib" in summary
        assert "connect_dns_tcp=not-observed" in summary
        assert "tls=not-observed" in summary
        assert "ttfb=not-observed" in summary
    else:
        assert "transport=pooled" in summary
        for phase in ("connect_dns_tcp", "tls", "ttfb"):
            assert re.search(rf"{phase}=\d+ms", summary), summary
    assert "request_id=test-request-id" in summary


def test_network_trace_records_request_id_and_connection_reuse():
    timings = validation._NetworkTimings()
    timings.trace("transport.pooled", {})
    timings.trace("http11.send_request_headers.started", {})
    timings.trace("http11.receive_response_headers.started", {})
    timings.trace(
        "http11.receive_response_headers.complete",
        {"return_value": (b"HTTP/1.1", 200, b"OK", [(b"x-request-id", b"test-request-id")])},
    )
    reason = timings.summary()
    assert "transport=pooled" in reason
    assert "connection=reused" in reason
    assert "request_id=test-request-id" in reason
    assert re.search(r"ttfb=\d+ms", reason)
    assert "ttfb_source=headers-complete" in reason
    timings.trace("response.headers", {"headers": [("request-id", "request-2")]})
    assert "request_id=request-2" in timings.summary()
    timings.trace("response.headers", {"headers": [("x-databricks-request-id", "request-3")]})
    assert "request_id=request-3" in timings.summary()
    timings.trace("response.headers", {"headers": [("x-request-id", "Bearer secret")]})
    assert "Bearer secret" not in timings.summary()


def test_network_trace_distinguishes_failed_response_headers():
    timings = validation._NetworkTimings()
    timings.trace("http11.receive_response_headers.started", {})
    timings.trace("http11.receive_response_headers.failed", {})
    summary = timings.summary()
    assert re.search(r"ttfb=\d+ms", summary)
    assert "ttfb_source=headers-failed" in summary
    assert "ttfb_source=headers-complete" not in summary


def test_network_trace_prefers_same_safe_request_id_as_forwarder():
    timings = validation._NetworkTimings()
    timings.trace(
        "response.headers",
        {"headers": [(b"x-request-id", b"preferred-id"), (b"request-id", b"secondary-id")]},
    )
    assert "request_id=preferred-id" in timings.summary()
    invalid = validation._NetworkTimings()
    invalid.trace("response.headers", {"headers": [(b"x-request-id", b"\xffsecret")]})
    assert "request_id=unavailable" in invalid.summary()
    invalid.trace(
        "response.headers",
        {"headers": [(b"x-request-id", b"\xffsecret"), (b"request-id", b"safe-id")]},
    )
    assert "request_id=safe-id" in invalid.summary()
    assert "secret" not in invalid.summary()


@pytest.mark.parametrize("harness", [ROUTER_HARNESS_CLAUDE_CODE, AGENT_CODEX])
def test_unsupported_result_carries_the_details_for_the_logs_row(harness, tmp_path, router):
    payload = {
        "is_supported": False,
        "metadata": {"routing_unsupported_reason": "insufficient_eligible_options"},
        "eligible_route_options": [{"model": "system.ai.claude-sonnet", "harness": "claude"}],
        "ineligible_route_options": [
            {
                "model": "system.ai.claude-haiku-4-5",
                "harness": "claude",
                "reason": "model_not_in_recipe",
            },
            {"model": "custom", "harness": "claude"},
            "malformed",
        ],
        "available_route_options": [
            {"model": "claude-sonnet-5-5", "harness": "claude_code"},
            {"model": "claude-sonnet-5-5", "harness": "codex"},
        ],
    }
    router.body = json.dumps(payload).encode()
    _, result = _run_check(router.url, tmp_path, available_harness=harness)
    assert isinstance(result.pop("validation_ms"), int)
    assert result == {
        "routing_disabled": True,
        "router_name": "stable",
        "routing_unsupported_reason": "insufficient_eligible_options",
        "eligible_route_options": [{"model": "system.ai.claude-sonnet", "harness": "claude"}],
        "ineligible_route_options": [
            {
                "model": "system.ai.claude-haiku-4-5",
                "harness": "claude",
                "reason": "model_not_in_recipe",
            },
            {"model": "custom", "harness": "claude", "reason": None},
        ],
        "available_route_options": [{"model": "claude-sonnet-5-5", "harness": harness}],
    }


def _validate(response, monkeypatch, available_harness=ROUTER_HARNESS_CLAUDE_CODE):
    monkeypatch.setattr(
        validation,
        "_http_post_json",
        Mock(side_effect=response)
        if isinstance(response, Exception)
        else Mock(return_value=response),
    )
    return validation.validate(
        "https://example.com",
        "test-token",
        [("m", "claude")],
        router_name="stable",
        available_harness=available_harness,
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ({}, True),
        ({"ISAAC_LAUNCH_MODE": "omni"}, False),
    ],
)
def test_enabled_skips_omnigent(source, expected):
    assert validation.is_route_validation_enabled(source) is expected
