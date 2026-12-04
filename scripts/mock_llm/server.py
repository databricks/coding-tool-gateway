"""Plain-HTTP loopback reverse proxy on 127.0.0.1 with deterministic Mock LLM responses.

Zero TLS MITM, zero CA installation, zero /etc/hosts changes, zero elevated privileges.
- LLM inference POST endpoints (/v1/messages, /responses, /chat/completions,
  :generateContent, :streamGenerateContent, /v1/messages/count_tokens) are served
  locally in milliseconds by MockLlmEngine.
- Non-inference control-plane endpoints routed through the same base URL (e.g.,
  /ai-gateway/anthropic/v1/models, /ai-gateway/codex/v1/models,
  /ai-gateway/routing/v1/routes:select, /ai-gateway/routing/v1/routes:validate,
  /ai-gateway/mcp-services/..., /ai-gateway/otel/...) are forwarded transparently
  over standard HTTPS to the real Databricks workspace.
"""

from __future__ import annotations

import argparse
import gzip
import http.client
import json
import os
import signal
import ssl
import threading
import time
import zlib
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from scripts.mock_llm.engine import MockLlmEngine, classify_inference_endpoint
from scripts.mock_llm.redaction import redact_json, redact_text

_HOP_BY_HOP_REQUEST = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "expect",
        "x-ug-mock-upstream",
    }
)
_HOP_BY_HOP_RESPONSE = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)


def _decompress_body(body: bytes, content_encoding: str | None) -> bytes:
    if not body or not content_encoding:
        return body
    enc = content_encoding.lower().strip()
    try:
        if enc == "gzip":
            return gzip.decompress(body)
        if enc == "deflate":
            return zlib.decompress(body)
    except OSError:
        return body
    return body


def _read_chunked_body(rfile: Any) -> bytes:
    chunks: list[bytes] = []
    while True:
        size_line = rfile.readline()
        if not size_line:
            break
        size_str = size_line.split(b";", 1)[0].strip()
        if not size_str:
            break
        chunk_size = int(size_str, 16)
        if chunk_size == 0:
            while True:
                trailer = rfile.readline()
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
            break
        chunks.append(rfile.read(chunk_size))
        rfile.readline()
    return b"".join(chunks)


class LoopbackMockLlmServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        default_upstream: str,
        state_dir: Path,
        mode: str = "mock",
    ) -> None:
        self.default_upstream = default_upstream.rstrip("/")
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.state_dir / "traffic-index.jsonl"
        self.mode = mode
        self.engine = MockLlmEngine()
        self.upstream_ssl_ctx = ssl.create_default_context()
        self._lock = threading.Lock()
        self._seq = 0
        super().__init__(server_address, _LoopbackHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def record_index(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, separators=(",", ":")) + "\n"
        with self._lock:
            with self.index_path.open("a", encoding="utf-8") as fh:
                fh.write(line)


class _LoopbackHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: LoopbackMockLlmServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_request_body(self) -> bytes:
        te = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in te:
            return _read_chunked_body(self.rfile)
        length_raw = self.headers.get("Content-Length")
        if not length_raw:
            return b""
        try:
            length = int(length_raw)
        except ValueError:
            return b""
        return self.rfile.read(length) if length > 0 else b""

    def _handle_all(self) -> None:
        started = time.monotonic()
        method = self.command.upper()
        path = self.path

        if method == "GET" and path == "/__ug_mock_llm_health":
            payload = json.dumps(
                {
                    "status": "ok",
                    "mode": self.server.mode,
                    "url": self.server.url,
                    "upstream": self.server.default_upstream,
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            self.close_connection = True
            return

        if self.headers.get("Expect", "").lower() == "100-continue":
            self.send_response_only(100, "Continue")
            self.end_headers()

        req_body = self._read_request_body()
        req_headers = list(self.headers.items())
        protocol = classify_inference_endpoint(method, path)
        seq = self.server.next_seq()

        if protocol is not None and self.server.mode == "mock":
            self._serve_mock(seq, started, protocol, method, path, req_headers, req_body)
            return

        self._forward_upstream(seq, started, protocol, method, path, req_headers, req_body)

    def _serve_mock(
        self,
        seq: int,
        started: float,
        protocol: str,
        method: str,
        path: str,
        req_headers: list[tuple[str, str]],
        req_body: bytes,
    ) -> None:
        req_encoding = next((v for k, v in req_headers if k.lower() == "content-encoding"), None)
        decoded_req = _decompress_body(req_body, req_encoding)
        mock_resp = self.server.engine.handle(
            protocol,
            path,
            {k.lower(): v for k, v in req_headers},
            decoded_req,
        )
        self.send_response(mock_resp.status_code)
        for key, value in mock_resp.headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(mock_resp.body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if method != "HEAD" and mock_resp.body:
            self.wfile.write(mock_resp.body)
        self.wfile.flush()
        self.close_connection = True

        elapsed_ms = int((time.monotonic() - started) * 1000)
        self.server.record_index(
            redact_json(
                {
                    "seq": seq,
                    "ts": datetime.now(UTC).isoformat(),
                    "method": method,
                    "path": path.split("?", 1)[0],
                    "status": mock_resp.status_code,
                    "intercepted": True,
                    "duration_ms": elapsed_ms,
                    **mock_resp.summary,
                }
            )
        )

    def _forward_upstream(
        self,
        seq: int,
        started: float,
        protocol: str | None,
        method: str,
        path: str,
        req_headers: list[tuple[str, str]],
        req_body: bytes,
    ) -> None:
        override = next(
            (v.strip() for k, v in req_headers if k.lower() == "x-ug-mock-upstream" and v.strip()),
            "",
        )
        upstream_url = (override or self.server.default_upstream).rstrip("/")
        parsed = urlsplit(upstream_url)
        if not parsed.hostname:
            err = json.dumps({"error": "no_upstream_configured"}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(err)
            self.close_connection = True
            return

        fwd_headers: dict[str, str] = {"Host": parsed.netloc}
        for key, value in req_headers:
            if key.lower() not in _HOP_BY_HOP_REQUEST:
                fwd_headers[key] = value
        if req_body or method in ("POST", "PUT", "PATCH"):
            fwd_headers["Content-Length"] = str(len(req_body))

        conn: http.client.HTTPConnection | None = None
        try:
            if parsed.scheme == "http":
                conn = http.client.HTTPConnection(
                    parsed.hostname,
                    parsed.port or 80,
                    timeout=180.0,
                )
            else:
                conn = http.client.HTTPSConnection(
                    parsed.hostname,
                    parsed.port or 443,
                    timeout=180.0,
                    context=self.server.upstream_ssl_ctx,
                )
            conn.request(method, path, body=req_body if req_body else None, headers=fwd_headers)
            resp = conn.getresponse()
            resp_headers = list(resp.getheaders())
            content_type = resp.getheader("Content-Type", "").lower()
            raw_cl = resp.getheader("Content-Length")
            is_sse = "text/event-stream" in content_type
            use_chunked = (
                (raw_cl is None or is_sse) and method != "HEAD" and resp.status not in (204, 304)
            )

            self.send_response(resp.status, resp.reason)
            for key, value in resp_headers:
                if key.lower() not in _HOP_BY_HOP_RESPONSE:
                    self.send_header(key, value)
            if use_chunked:
                self.send_header("Transfer-Encoding", "chunked")
            elif raw_cl is not None:
                self.send_header("Content-Length", raw_cl)
            self.send_header("Connection", "close")
            self.end_headers()

            if method != "HEAD" and resp.status not in (204, 304):
                while True:
                    chunk = resp.read1(16384)
                    if not chunk:
                        break
                    try:
                        if use_chunked:
                            self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii"))
                            self.wfile.write(chunk)
                            self.wfile.write(b"\r\n")
                        else:
                            self.wfile.write(chunk)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        break
                if use_chunked:
                    try:
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            self.close_connection = True
            elapsed_ms = int((time.monotonic() - started) * 1000)
            self.server.record_index(
                {
                    "seq": seq,
                    "ts": datetime.now(UTC).isoformat(),
                    "method": method,
                    "path": path.split("?", 1)[0],
                    "status": resp.status,
                    "intercepted": False,
                    "protocol": protocol,
                    "duration_ms": elapsed_ms,
                }
            )
        except Exception as exc:
            err = json.dumps(
                {"error": "upstream_forward_failed", "detail": redact_text(str(exc))}
            ).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(err)
            self.close_connection = True
            self.server.record_index(
                {
                    "seq": seq,
                    "ts": datetime.now(UTC).isoformat(),
                    "method": method,
                    "path": path.split("?", 1)[0],
                    "status": 502,
                    "intercepted": False,
                    "error": type(exc).__name__,
                }
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    do_GET = _handle_all
    do_POST = _handle_all
    do_PUT = _handle_all
    do_PATCH = _handle_all
    do_DELETE = _handle_all
    do_HEAD = _handle_all
    do_OPTIONS = _handle_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Loopback Mock LLM server for unity-gateway CI")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--upstream", default="")
    parser.add_argument("--mode", choices=("mock", "passthrough"), default="mock")
    parser.add_argument("--state-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    srv = LoopbackMockLlmServer(
        ("127.0.0.1", args.port),
        default_upstream=args.upstream,
        state_dir=args.state_dir,
        mode=args.mode,
    )

    def _shutdown(signum: int, _frame: Any) -> None:
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    ready_path = args.state_dir / "ready.json"
    ready_tmp = args.state_dir / "ready.json.tmp"
    ready_tmp.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "url": srv.url,
                "mode": args.mode,
                "upstream": srv.default_upstream,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    ready_tmp.replace(ready_path)
    print(f"[mock-llm] listening on {srv.url} mode={args.mode}", flush=True)
    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
