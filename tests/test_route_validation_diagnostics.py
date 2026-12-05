"""Timeout diagnostics through real transports in isolated Python processes."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ucode.smart_routing.route_validation import _probe_wait_site


@pytest.mark.parametrize("disable_pool", ["0", "1"], ids=["pooled", "urllib"])
def test_validation_timeout_publishes_only_allowlisted_wait_site(tmp_path, disable_pool):
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            try:
                # Keep socket reads alive beyond the validation deadline.
                while not stop.wait(0.1):
                    self.wfile.write(b" ")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    script = """
import json, sys
from pathlib import Path
from ucode.smart_routing import route_validation, session_env
controls = Path(sys.argv[2]) / 'controls.json'
result = route_validation.start(
    sys.argv[1], 'private-test-token', [('private-model', 'claude')],
    router_name='stable', session_controls=controls,
).result(timeout=20)
assert json.loads(session_env.validation_result_path(controls).read_text()) == result
assert session_env.session_routing_enabled(controls) is False
print(json.dumps(result))
"""
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.lower().endswith("_proxy")
            }
            env.update(
                HOME=str(tmp_path),
                USERPROFILE=str(tmp_path),
                UG_NO_POOLED_HTTP=disable_pool,
                UG_ENABLE_METRICS_EXPORT="0",
                NO_PROXY="127.0.0.1",
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    f"http://127.0.0.1:{server.server_port}",
                    str(tmp_path),
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=25,
                check=True,
            )
        finally:
            stop.set()
            server.shutdown()
            worker.join(timeout=2)
    verdict = json.loads(result.stdout)
    assert verdict["validation_failure_reason"] == "Smart Router didn't respond in time"
    diagnostics = verdict["validation_diagnostics"]
    site = diagnostics.split("probe_wait=", 1)[1]
    assert site in {"socket.readinto", "httpcore._backends.sync.read"}
    assert all(value not in diagnostics for value in ("private-", str(tmp_path), "127.0.0.1"))


def test_probe_wait_site_handles_unstarted_finished_and_non_network_threads():
    worker = threading.Thread(target=lambda: None)
    assert _probe_wait_site(worker) == "not-running"
    worker.start()
    worker.join(timeout=2)
    assert _probe_wait_site(worker) == "not-running"
    assert _probe_wait_site(threading.current_thread()) == "unavailable"


def test_probe_wait_site_preserves_timeout_when_stack_inspection_is_denied():
    script = """
import sys, threading
from ucode.smart_routing.route_validation import _probe_wait_site
def audit(event, args):
    if event == 'sys._current_frames':
        raise RuntimeError('private audit reason')
sys.addaudithook(audit)
assert _probe_wait_site(threading.current_thread()) == 'unavailable'
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=10, stdin=subprocess.DEVNULL)
