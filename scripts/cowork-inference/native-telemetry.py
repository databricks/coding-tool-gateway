"""Private CI OTLP sink: persist validated metadata, never native content or headers."""

import argparse
import importlib.metadata
import json
import os
import platform
import re
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from ucode.smart_routing.routing import unwrap_anthropic_gateway_model

MAX_BODY = 1024 * 1024
MAX_EVENTS = 2000
MAX_BYTES = 2 * 1024 * 1024
ID = re.compile(
    r"(?:[0-9a-f]{16}|[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|a[0-9a-f]{16})"
)
MODEL = re.compile(
    r"(?:system\.ai\.|anthropic-aigw-|claude-|glm-|gpt-|databricks-)[A-Za-z0-9_.\[\]-]{1,180}"
)
IDENTITIES = {
    "session.id": "session_id",
    "session_id": "session_id",
    "agent.id": "child_id",
    "agent_id": "child_id",
    "gen_ai.agent.id": "child_id",
    "gen_ai.conversation.id": "session_id",
    "request.id": "request_id",
    "request_id": "request_id",
}
MODELS = {
    "gen_ai.request.model": "request_model",
    "gen_ai.response.model": "response_model",
    "model": "request_model",
}
ERRORS = {
    "TimeoutError",
    "ReadTimeout",
    "ConnectTimeout",
    "APIConnectionError",
    "RateLimitError",
    "AuthenticationError",
    "BadRequestError",
    "CancelledError",
}


def attributes(items, models):
    result = {}
    for item in items:
        value = item.value
        if item.key in IDENTITIES and value.WhichOneof("value") == "string_value":
            if ID.fullmatch(value.string_value):
                result[IDENTITIES[item.key]] = value.string_value
        elif item.key in MODELS and value.WhichOneof("value") == "string_value":
            if value.string_value in models:
                result[MODELS[item.key]] = value.string_value
        elif item.key == "http.response.status_code" and value.WhichOneof("value") == "int_value":
            if 100 <= value.int_value <= 599:
                result["http_status"] = value.int_value
        elif item.key in ("error.type", "exception.type"):
            category = value.string_value.rsplit(".", 1)[-1]
            if category in ERRORS:
                result["error_type"] = category
    return result


def identifier(value, length):
    return value.hex() if len(value) == length and any(value) else None


def timestamp(value):
    return value if 0 < value < 4_102_444_800_000_000_000 else None


def profile_models(profile):
    names = set()
    settings = json.loads(profile.read_text(encoding="utf-8-sig"))
    for item in settings.get("inferenceModels", [])[:256]:
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(name, str) and MODEL.fullmatch(name):
            names.add(name)
            decoded = unwrap_anthropic_gateway_model(name, hosted_only=False)
            names.update((decoded, decoded.removeprefix("system.ai.")))
    return names


class Capture:
    def __init__(self, directory, models=()):
        self.models = frozenset(models)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "native-telemetry.jsonl"
        self.stream = os.fdopen(
            os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
        )
        self.count = 0
        self.size = 0
        self.dropped = 0
        self.limited = False
        self.write_error = False
        self.received_spans = 0
        self.received_logs = 0
        self.server = HTTPServer(("127.0.0.1", 0), self.handler())
        self.server.timeout = 0.5
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = None
        context = {
            "collector_python_version": platform.python_version(),
            "collector_mcp_version": importlib.metadata.version("mcp"),
        }
        context = {
            key: value if re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,60}", value) else None
            for key, value in context.items()
        }
        for key, pattern in {
            "GITHUB_RUN_ID": r"[0-9]{1,24}",
            "GITHUB_RUN_ATTEMPT": r"[0-9]{1,8}",
            "GITHUB_JOB": r"[A-Za-z0-9_-]{1,100}",
            "GITHUB_SHA": r"[0-9a-f]{40}",
        }.items():
            value = os.environ.get(key, "")
            context[key.lower()] = value if re.fullmatch(pattern, value) else None
        self.write(
            {
                "event": "capture_started",
                "context": context,
                "unavailable": [
                    "native_request_dispatch_without_export",
                    "native_ids_not_emitted_by_exporter",
                ],
            }
        )

    def write(self, event):
        row = {
            "received_unix_ns": time.time_ns(),
            "received_monotonic_ns": time.monotonic_ns(),
            **event,
        }
        line = json.dumps(row, separators=(",", ":")) + "\n"
        if self.count >= MAX_EVENTS - 1 or self.size + len(line.encode()) + 512 > MAX_BYTES:
            self.dropped += 1
            if self.limited:
                return
            self.limited = True
            line = (
                json.dumps({"event": "capture_limit_reached", "received_unix_ns": time.time_ns()})
                + "\n"
            )
        try:
            self.stream.write(line)
            self.stream.flush()
            self.count += 1
            self.size += len(line.encode())
        except OSError:
            self.write_error = True

    def receive(self, payload, logs=False):
        resources = payload.resource_logs if logs else payload.resource_spans
        for resource in resources:
            common = attributes(resource.resource.attributes, self.models)
            scopes = resource.scope_logs if logs else resource.scope_spans
            for scope in scopes:
                records = scope.log_records if logs else scope.spans
                for record in records:
                    if logs:
                        self.received_logs += 1
                    else:
                        self.received_spans += 1
                    row = {
                        "event": "otlp_log" if logs else "otlp_span",
                        "session_id": None,
                        "child_id": None,
                        "request_id": None,
                        "request_model": None,
                        "response_model": None,
                        "trace_id": identifier(record.trace_id, 16),
                        "span_id": identifier(record.span_id, 8),
                        **common,
                        **attributes(record.attributes, self.models),
                    }
                    if logs:
                        row.update(
                            time_unix_ns=timestamp(record.time_unix_nano),
                            severity=record.severity_number
                            if 0 <= record.severity_number <= 24
                            else None,
                        )
                    else:
                        row.update(
                            parent_span_id=identifier(record.parent_span_id, 8),
                            start_unix_ns=timestamp(record.start_time_unix_nano),
                            end_unix_ns=timestamp(record.end_time_unix_nano),
                            status=record.status.code if record.status.code in (0, 1, 2) else None,
                            span_kind=record.kind if record.kind in range(6) else None,
                        )
                    self.write(row)
                    if not logs:
                        for event in record.events:
                            self.write(
                                {
                                    "event": "otlp_span_event",
                                    "trace_id": row["trace_id"],
                                    "span_id": row["span_id"],
                                    "time_unix_ns": timestamp(event.time_unix_nano),
                                    "category": "exception"
                                    if event.name == "exception"
                                    else "unclassified",
                                    **attributes(event.attributes, self.models),
                                }
                            )

    def handler(self):
        capture = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def do_POST(self):
                if self.path not in ("/v1/traces", "/v1/logs"):
                    self.send_error(404)
                    return
                try:
                    size = int(self.headers.get("Content-Length", "-1"))
                    if not 0 <= size <= MAX_BODY:
                        raise ValueError
                    body = self.rfile.read(size)
                    if len(body) != size:
                        raise ValueError
                    encoding = self.headers.get("Content-Encoding", "identity")
                    if encoding == "gzip":
                        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                        body = decoder.decompress(body, MAX_BODY + 1)
                        if len(body) > MAX_BODY or not decoder.eof or decoder.unused_data:
                            raise ValueError
                    elif encoding != "identity":
                        raise ValueError
                    payload = (
                        ExportLogsServiceRequest()
                        if self.path == "/v1/logs"
                        else ExportTraceServiceRequest()
                    )
                    if (
                        self.headers.get("Content-Type", "").split(";", 1)[0]
                        != "application/x-protobuf"
                    ):
                        raise ValueError
                    payload.ParseFromString(body)
                    capture.receive(payload, self.path == "/v1/logs")
                except Exception:
                    # Parser exceptions may contain the rejected native content.
                    capture.write({"event": "capture_rejected_payload"})
                    self.send_error(400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        return Handler

    def start(self):
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def close(self):
        if self.thread:
            self.server.shutdown()
            self.thread.join(3)
        self.server.server_close()
        self.write(
            {
                "event": "capture_stopped",
                "dropped_events": self.dropped,
                "write_error": self.write_error,
                "received_spans": self.received_spans,
                "received_logs": self.received_logs,
            }
        )
        self.stream.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Use a disposable GitHub runner")
    capture = Capture(args.output, profile_models(args.profile))
    args.ready.write_text(capture.endpoint, encoding="utf-8")
    deadline = time.monotonic() + 1800
    try:
        while time.monotonic() < deadline and args.ready.exists():
            capture.server.handle_request()
    finally:
        capture.close()


if __name__ == "__main__":
    main()
