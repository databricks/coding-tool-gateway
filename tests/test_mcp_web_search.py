"""Tests for the web_search stdio MCP server."""

from __future__ import annotations

import http.client
import io
import json

from ucode import mcp_web_search

WS = "https://example.databricks.com"


def _drive(requests: list[dict]) -> list[dict]:
    """Run `serve()` over a synthetic stdin and return parsed responses."""
    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    mcp_web_search.serve(stdin=stdin, stdout=stdout)
    out = stdout.getvalue().strip().splitlines()
    return [json.loads(line) for line in out]


class TestInitialize:
    def test_returns_protocol_and_server_info(self):
        responses = _drive([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}])
        assert len(responses) == 1
        result = responses[0]["result"]
        assert result["protocolVersion"] == mcp_web_search.PROTOCOL_VERSION
        assert result["serverInfo"]["name"] == mcp_web_search.SERVER_NAME
        assert "tools" in result["capabilities"]


class TestNotifications:
    def test_initialized_notification_produces_no_response(self):
        responses = _drive([{"jsonrpc": "2.0", "method": "notifications/initialized"}])
        assert responses == []


class TestToolsList:
    def test_lists_web_search_tool(self):
        responses = _drive([{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
        tools = responses[0]["result"]["tools"]
        assert len(tools) == 1
        assert tools[0]["name"] == "web_search"
        assert "web" in tools[0]["description"].lower()
        assert tools[0]["inputSchema"]["required"] == ["query"]


class TestToolsCallErrors:
    def test_unknown_tool_name_returns_protocol_error(self):
        responses = _drive(
            [
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "not_a_real_tool", "arguments": {}},
                }
            ]
        )
        assert "error" in responses[0]
        assert responses[0]["error"]["code"] == -32602


class TestProtocolErrors:
    def test_unknown_method(self):
        responses = _drive([{"jsonrpc": "2.0", "id": 8, "method": "frobnicate"}])
        assert responses[0]["error"]["code"] == -32601

    def test_invalid_json_emits_parse_error(self):
        stdin = io.StringIO("not json\n")
        stdout = io.StringIO()
        mcp_web_search.serve(stdin=stdin, stdout=stdout)
        line = stdout.getvalue().strip()
        payload = json.loads(line)
        assert payload["error"]["code"] == -32700


class TestExtractText:
    def test_concatenates_all_message_text_chunks(self):
        payload = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "a"},
                        {"type": "other", "text": "skip"},
                        {"type": "output_text", "text": "b"},
                    ],
                }
            ]
        }
        assert mcp_web_search._extract_response_text(payload) == "a\nb"

    def test_skips_non_message_items(self):
        payload = {
            "output": [
                {"type": "reasoning", "content": [{"type": "output_text", "text": "hidden"}]},
            ]
        }
        assert mcp_web_search._extract_response_text(payload) == ""


class TestCallResponsesApiConnectRetry:
    def _configure(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", WS)
        monkeypatch.setenv("UCODE_WEB_SEARCH_MODEL", "databricks-gpt-5")
        monkeypatch.setattr(mcp_web_search, "get_databricks_token", lambda ws, profile=None: "tok")

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"output": []}).encode("utf-8")

    def _network(self, monkeypatch, errors, *, send_error=None, header_error=None):
        attempts = []
        writes = []
        sleeps = []
        timeouts = []
        connections = []

        class Socket:
            def sendall(self, data):
                writes.append(data)
                if send_error is not None:
                    raise send_error

            def makefile(self, _mode):
                if header_error is not None:
                    raise header_error
                body = b'{"output": []}'
                return io.BytesIO(
                    b"HTTP/1.1 200 OK\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )

            def settimeout(self, timeout):
                timeouts.append(timeout)

            def close(self):
                pass

        def connect(connection):
            attempts.append(connection.timeout)
            connections.append(connection)
            if errors:
                raise errors.pop(0)
            connection.sock = Socket()

        monkeypatch.setattr(http.client.HTTPSConnection, "connect", connect)
        monkeypatch.setattr(mcp_web_search.time, "sleep", sleeps.append)
        return attempts, writes, sleeps, timeouts, connections
