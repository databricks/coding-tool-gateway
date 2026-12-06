"""Tests for the `ug mcp-proxy` stdio<->streamable-HTTP bridge."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import anyio
import pytest

from ucode import mcp_proxy

WS = "https://example.databricks.com"
URL = f"{WS}/api/2.0/mcp/functions/system/ai"


def _runtime_dependencies() -> list[str]:
    project = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())[
        "project"
    ]
    return project["dependencies"]


def test_httpx_is_a_direct_runtime_dependency():
    assert any(dependency.startswith("httpx") for dependency in _runtime_dependencies())


def test_mcp_dependency_is_uncapped():
    # The proxy works against both mcp 1.x (httpx) and mcp 2.x (httpx2) via a
    # single code path (see mcp_proxy._httpx / _run), so `mcp` must NOT be capped
    # below 2 — a fresh install resolving mcp 2.x should work, not break (#307).
    mcp_specs = [d for d in _runtime_dependencies() if d.replace(" ", "").startswith("mcp")]
    assert mcp_specs, "mcp must be a direct dependency"
    assert not any("<2" in spec.replace(" ", "") for spec in mcp_specs), mcp_specs


def test_selected_httpx_matches_the_installed_mcp_sdk():
    # `_httpx()` must return the HTTP flavor the installed SDK is built on:
    # httpx2 for mcp 2.x, httpx for mcp 1.x. Using the wrong one makes the
    # transport reject our AsyncClient/Auth.
    from importlib.metadata import version

    from packaging.version import Version

    selected = mcp_proxy._httpx().__name__
    if Version(version("mcp")) >= Version("2"):
        assert selected == "httpx2"
    else:
        assert selected == "httpx"


def test_proxy_imports_the_streamable_http_client_shared_by_both_majors():
    # `streamable_http_client` (2.x-native, and re-exported by mcp 1.28+) is the
    # symbol the single code path relies on; a rename in a resolved SDK fails here.
    assert mcp_proxy.streamable_http_client is not None
    assert mcp_proxy.stdio_server is not None


@pytest.mark.parametrize(
    ("client_info", "expected"),
    [
        ({"name": "codex-mcp-client", "version": "0.58.0"}, "codex-mcp-client/0.58.0"),
        ({"name": "Cursor MCP", "version": "1 beta"}, "Cursor_MCP/1_beta"),
        ({"name": "future-agent"}, "future-agent"),
    ],
)
def test_client_user_agent_comes_from_initialize_client_info(client_info, expected):
    request = mcp_proxy.JSONRPCRequest(
        jsonrpc="2.0",
        id=1,
        method="initialize",
        params={"clientInfo": client_info},
    )

    assert mcp_proxy._client_user_agent(request) == mcp_proxy.ucode_user_agent(
        mcp_proxy.ug_version(), expected
    )


def test_client_user_agent_bounds_long_client_metadata():
    request = mcp_proxy.JSONRPCRequest(
        jsonrpc="2.0",
        id=1,
        method="initialize",
        params={"clientInfo": {"name": "n" * 10000, "version": "v" * 10000}},
    )

    assert mcp_proxy._client_user_agent(request) == mcp_proxy.ucode_user_agent(
        mcp_proxy.ug_version(), f"{'n' * 64}/{'v' * 64}"
    )


@pytest.mark.parametrize(
    "message",
    [
        mcp_proxy.JSONRPCRequest(jsonrpc="2.0", id=1, method="tools/list"),
        mcp_proxy.JSONRPCRequest(
            jsonrpc="2.0", id=1, method="initialize", params={"clientInfo": {"name": ""}}
        ),
        mcp_proxy.JSONRPCRequest(
            jsonrpc="2.0", id=1, method="initialize", params={"clientInfo": "codex"}
        ),
    ],
)
def test_client_user_agent_ignores_non_initialize_or_invalid_client_info(message):
    assert mcp_proxy._client_user_agent(message) is None


def test_bridge_sets_client_user_agent_before_forwarding_initialize():
    client_user_agents = []
    expected = mcp_proxy.ucode_user_agent(mcp_proxy.ug_version(), "cursor-vscode/1.7.0")

    class CheckingSend:
        def __init__(self, stream):
            self.stream = stream

        async def __aenter__(self):
            await self.stream.__aenter__()
            return self

        async def __aexit__(self, *args):
            return await self.stream.__aexit__(*args)

        async def send(self, message):
            assert client_user_agents == [expected]
            await self.stream.send(message)

    async def scenario():
        source_send, source_read = anyio.create_memory_object_stream(1)
        dest_send, dest_read = anyio.create_memory_object_stream(1)
        bridge = mcp_proxy._McpBridge(
            mcp_proxy._ConnectionLogin(URL, WS, "p"), client_user_agents.append
        )
        initialize = mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCRequest(
                jsonrpc="2.0",
                id=1,
                method="initialize",
                params={"clientInfo": {"name": "cursor-vscode", "version": "1.7.0"}},
            )
        )
        async with anyio.create_task_group() as tg:
            tg.start_soon(bridge.pump_client, source_read, CheckingSend(dest_send))
            await source_send.send(initialize)
            assert await dest_read.receive() is initialize
            tg.cancel_scope.cancel()

    anyio.run(scenario)


CONN_URL = f"{WS}/ai-gateway/mcp-services/system.ai.github"


class TestMcpBridgeConnectionLogin:
    @staticmethod
    def _login_url_failure(kind, service="google_calendar", request_id=1, login_url=None):
        from mcp.types import ErrorData

        login_url = login_url or f"{WS}/mcp-service-login?name=system.ai.{service}&o=123"
        text = (
            f"{service} is not connected for this user, or its credential has expired or "
            f"been revoked. Do not retry this tool or call any other {service} tool: every "
            "call will fail the same way until the user reconnects. Stop and tell the user "
            "exactly how to connect, then continue once they confirm it is connected. "
            f"Open {login_url} and sign in."
        )
        if kind == "tool-error":
            payload = mcp_proxy.JSONRPCResponse(
                jsonrpc="2.0",
                id=request_id,
                result={"isError": True, "content": [{"type": "text", "text": text}]},
            )
        else:
            payload = mcp_proxy.JSONRPCError(
                jsonrpc="2.0",
                id=request_id,
                error=ErrorData(
                    code=-32042,
                    message="Sign-in required",
                    data={
                        "elicitations": [
                            {"mode": "url", "url": login_url, "elicitationId": "sign-in"}
                        ]
                    },
                ),
            )
        return mcp_proxy.SessionMessage(payload)

    @pytest.mark.parametrize(
        "login_url",
        [
            "https://other.example/mcp-service-login?name=system.ai.google_calendar",
            f"{WS}/mcp-service-login?name=system.ai.gmail",
            f"{WS}/mcp-service-login?name=system.ai.google_calendar&name=system.ai.gmail",
            f"{WS}/mcp-service-login?name=system.ai.google_calendar#other",
            f"{WS}/mcp-service-login-extra?name=system.ai.google_calendar",
            f"{WS}/mcp-approval?name=system.ai.google_calendar",
            "https://example.databricks.com@other.example/mcp-service-login?name=system.ai.google_calendar",
            "http://example.databricks.com/mcp-service-login?name=system.ai.google_calendar",
            "https://[invalid/mcp-service-login?name=system.ai.google_calendar",
        ],
    )
    def test_login_url_rejects_other_destinations(self, login_url):
        url = f"{WS}/ai-gateway/mcp-services/system.ai.google_calendar"
        assert not mcp_proxy._ConnectionLogin(url, WS, "p").is_login_url(login_url)

    @staticmethod
    def _request(request_id=1):
        return mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCRequest(
                jsonrpc="2.0",
                id=request_id,
                method="tools/list",
            )
        )

    @staticmethod
    def _tool_call_request(request_id=1, name="search_pull_requests"):
        return mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCRequest(
                jsonrpc="2.0",
                id=request_id,
                method="tools/call",
                params={"name": name, "arguments": {}},
            )
        )

    @staticmethod
    def _error(code=mcp_proxy.CONNECTION_AUTH_REQUIRED_ERROR_CODE, request_id=1):
        from mcp.types import ErrorData

        return mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCError(
                jsonrpc="2.0",
                id=request_id,
                error=ErrorData(code=code, message="authentication required"),
            )
        )

    @staticmethod
    def _response(request_id=1):
        return mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCResponse(
                jsonrpc="2.0",
                id=request_id,
                result={"tools": []},
            )
        )

    def test_initialize_advertises_tool_list_changes(self):
        async def scenario():
            from_upstream, upstream_read = anyio.create_memory_object_stream(1)
            to_client, client_receive = anyio.create_memory_object_stream(1)
            to_upstream, _ = anyio.create_memory_object_stream(1)
            bridge = mcp_proxy._McpBridge(mcp_proxy._ConnectionLogin(CONN_URL, WS, "p"))
            bridge.pending_requests[1] = mcp_proxy.SessionMessage(
                mcp_proxy.JSONRPCRequest(
                    jsonrpc="2.0",
                    id=1,
                    method="initialize",
                    params={},
                )
            )
            response = mcp_proxy.SessionMessage(
                mcp_proxy.JSONRPCResponse(
                    jsonrpc="2.0",
                    id=1,
                    result={"capabilities": {"tools": {}}},
                )
            )

            async with anyio.create_task_group() as tg:
                tg.start_soon(bridge.pump_upstream, upstream_read, to_client, to_upstream)
                with anyio.fail_after(1):
                    await from_upstream.send(response)
                    received = (await client_receive.receive()).message
                    assert isinstance(received, mcp_proxy.JSONRPCResponse)
                    assert received.result["capabilities"]["tools"]["listChanged"] is True
                tg.cancel_scope.cancel()

        anyio.run(scenario)

    def test_initialize_without_connection_preserves_capabilities(self):
        async def scenario():
            to_client, client_receive = anyio.create_memory_object_stream(1)
            from_upstream, upstream_read = anyio.create_memory_object_stream(1)
            to_upstream, _ = anyio.create_memory_object_stream(1)
            bridge = mcp_proxy._McpBridge(
                mcp_proxy._ConnectionLogin(CONN_URL, WS, "p", use_pat=True)
            )
            bridge.pending_requests[1] = mcp_proxy.SessionMessage(
                mcp_proxy.JSONRPCRequest(
                    jsonrpc="2.0",
                    id=1,
                    method="initialize",
                    params={},
                )
            )
            response = mcp_proxy.SessionMessage(
                mcp_proxy.JSONRPCResponse(
                    jsonrpc="2.0",
                    id=1,
                    result={"capabilities": {"tools": {}}},
                )
            )

            async with anyio.create_task_group() as tg:
                tg.start_soon(bridge.pump_upstream, upstream_read, to_client, to_upstream)
                with anyio.fail_after(1):
                    await from_upstream.send(response)
                    assert await client_receive.receive() is response
                tg.cancel_scope.cancel()

        anyio.run(scenario)

    def test_notifications_are_forwarded_without_becoming_pending_requests(self):
        from mcp.types import JSONRPCNotification

        async def scenario():
            source_send, source_read = anyio.create_memory_object_stream(1)
            dest_send, dest_read = anyio.create_memory_object_stream(1)
            bridge = mcp_proxy._McpBridge(mcp_proxy._ConnectionLogin(CONN_URL, WS, "p"))
            notification = mcp_proxy.SessionMessage(
                JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized")
            )
            await source_send.send(notification)
            await source_send.aclose()

            await bridge.pump_client(source_read, dest_send)
            assert await dest_read.receive() is notification
            assert bridge.pending_requests == {}

        anyio.run(scenario)


def test_http_error_status_without_a_json_rpc_body_reports_only_the_status():
    # mcp 1.x raises HTTPStatusError for such a response inside the transport task group.
    httpx_module = mcp_proxy._httpx()
    request = httpx_module.Request("POST", f"{URL}?o=123&token=query-secret")
    try:
        httpx_module.Response(502, request=request).raise_for_status()
    except httpx_module.HTTPStatusError as raised:
        status_error = raised
    assert "query-secret" in str(status_error)

    error = mcp_proxy._unwrap_proxy_error(ExceptionGroup("transport", [status_error]))

    assert isinstance(error, mcp_proxy.ProxyTransportError)
    assert "HTTP 502" in str(error)
    assert "query-secret" not in str(error)
    assert URL not in str(error)


SIGN_IN_ERROR = {
    "code": -32006,
    "message": "You're not signed in. Sign in at https://example.databricks.com/mcp-service-login.",
}


def test_bridge_preserves_negotiated_protocol_on_http_requests():
    from mcp.shared.message import ClientMessageMetadata
    from mcp.types import JSONRPCMessage

    def session_message(payload, metadata=None):
        # SDK 1.x wraps JSON-RPC messages; SDK 2.x uses their concrete types.
        if hasattr(JSONRPCMessage, "model_validate"):
            payload = JSONRPCMessage(payload)
        return mcp_proxy.SessionMessage(payload, metadata=metadata)

    async def scenario():
        http = mcp_proxy._httpx()
        requests = []
        get_headers = []
        version = "2025-03-26"

        def upstream(request):
            if request.method != "POST":
                get_headers.append(dict(request.headers))
                return http.Response(405)
            body = json.loads(request.content)
            requests.append((body, dict(request.headers)))
            if body["method"] == "initialize":
                result = {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "test", "version": "1"},
                }
            elif "id" not in body:
                return http.Response(202)
            else:
                result = {"tools": []}
            return http.Response(
                200,
                headers={"content-type": "application/json", "mcp-session-id": "test-session"},
                json={"jsonrpc": "2.0", "id": body["id"], "result": result},
            )

        send, incoming = anyio.create_memory_object_stream(1)
        outgoing, receive = anyio.create_memory_object_stream(1)
        bridge = mcp_proxy._McpBridge(mcp_proxy._ConnectionLogin(URL, WS, None))
        async with http.AsyncClient(transport=http.MockTransport(upstream)) as client:
            async with mcp_proxy.streamable_http_client(URL, http_client=client) as streams:
                async with anyio.create_task_group() as group:
                    group.start_soon(bridge.pump_client, incoming, streams[1], outgoing)
                    group.start_soon(bridge.pump_upstream, streams[0], outgoing, streams[1])
                    with anyio.fail_after(3):
                        await send.send(
                            session_message(
                                mcp_proxy.JSONRPCRequest(
                                    jsonrpc="2.0",
                                    id=1,
                                    method="initialize",
                                    params={
                                        "protocolVersion": "2025-06-18",
                                        "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"},
                                    },
                                )
                            )
                        )
                        await receive.receive()
                        await send.send(
                            session_message(
                                mcp_proxy.JSONRPCNotification(
                                    jsonrpc="2.0",
                                    method="notifications/initialized",
                                )
                            )
                        )
                        metadata = ClientMessageMetadata(resumption_token=None)
                        if hasattr(metadata, "headers"):
                            metadata.headers = {
                                "X-Test": "preserved",
                                "MCP-Protocol-Version": "stale",
                                "mcp-protocol-version": "also-stale",
                            }
                        original_headers = (
                            dict(metadata.headers) if hasattr(metadata, "headers") else None
                        )
                        await send.send(
                            session_message(
                                mcp_proxy.JSONRPCRequest(
                                    jsonrpc="2.0",
                                    id=2,
                                    method="tools/list",
                                ),
                                metadata=metadata,
                            )
                        )
                        await receive.receive()
                    group.cancel_scope.cancel()
        assert "mcp-protocol-version" not in requests[0][1]
        assert all(headers.get("mcp-protocol-version") == version for _, headers in requests[1:])
        assert get_headers and all(
            headers.get("mcp-protocol-version") == version for headers in get_headers
        )
        if hasattr(metadata, "headers"):
            assert requests[-1][1]["x-test"] == "preserved"
            assert metadata.headers == original_headers

    anyio.run(scenario)


@pytest.mark.parametrize(
    "version", [None, 123, "２０２５-０３-２６", "2025-03-26\r\nX-Injected: yes"]
)
def test_bridge_does_not_invent_or_forward_an_invalid_protocol_header(version):
    async def scenario():
        bridge = mcp_proxy._McpBridge(mcp_proxy._ConnectionLogin(URL, WS, None))
        send, incoming = anyio.create_memory_object_stream(1)
        outgoing, receive = anyio.create_memory_object_stream(1)
        upstream, _ = anyio.create_memory_object_stream(1)
        bridge.pending_requests[1] = mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCRequest(jsonrpc="2.0", id=1, method="initialize")
        )
        result = {"capabilities": {}, "serverInfo": {"name": "test", "version": "1"}}
        if version is not None:
            result["protocolVersion"] = version
        response = mcp_proxy.SessionMessage(
            mcp_proxy.JSONRPCResponse(jsonrpc="2.0", id=1, result=result)
        )
        async with anyio.create_task_group() as group:
            group.start_soon(bridge.pump_upstream, incoming, outgoing, upstream)
            with anyio.fail_after(3):
                await send.send(response)
                assert await receive.receive() == response
                assert bridge.protocol_version is None
            group.cancel_scope.cancel()

    anyio.run(scenario)
