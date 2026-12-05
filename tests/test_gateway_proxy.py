"""Tests for the relayed refresh proxy header handling."""

from __future__ import annotations

import base64
import io
import json
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from ucode import gateway_proxy


def _make_jwt(exp: float | None) -> str:
    """A minimal JWT-shaped token whose payload carries `exp` (or none)."""
    claims = {"exp": exp} if exp is not None else {"sub": "x"}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{payload}.sig"


class _FakeHandler:
    """Minimal stand-in exposing a `.headers` mapping like BaseHTTPRequestHandler."""

    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


class TestForwardedRequestHeaders:
    def test_injects_swap_header_with_bearer(self):
        handler = _FakeHandler({"Authorization": "Bearer anthropic-oauth"})
        out = gateway_proxy.forwarded_request_headers(handler, "dbx-token")
        assert out["X-Databricks-AI-Gateway-Token"] == "Bearer dbx-token"

    def test_passes_authorization_through_untouched(self):
        # The caller's Anthropic OAuth must survive verbatim — the proxy never
        # reads or rewrites it.
        handler = _FakeHandler({"Authorization": "Bearer anthropic-oauth"})
        out = gateway_proxy.forwarded_request_headers(handler, "dbx-token")
        assert out["Authorization"] == "Bearer anthropic-oauth"

    def test_requests_identity_encoding_unless_client_asks(self):
        # Codex sends no Accept-Encoding and can't decode gzip; httpx would otherwise ask for it.
        out = gateway_proxy.forwarded_request_headers(_FakeHandler({}), "t")
        assert out["Accept-Encoding"] == "identity"
        handler = _FakeHandler({"accept-encoding": "gzip, br"})
        out = gateway_proxy.forwarded_request_headers(handler, "t")
        assert out["accept-encoding"] == "gzip, br"
        assert "Accept-Encoding" not in out

    def test_overwrites_client_supplied_swap_header(self):
        # A stale settings.json value must not survive; the proxy replaces it.
        handler = _FakeHandler({"X-Databricks-AI-Gateway-Token": "Bearer stale"})
        out = gateway_proxy.forwarded_request_headers(handler, "fresh")
        assert out["X-Databricks-AI-Gateway-Token"] == "Bearer fresh"

    def test_overwrites_authorization_header(self):
        handler = _FakeHandler({"Authorization": "Bearer stale"})
        out = gateway_proxy.forwarded_request_headers(
            handler, "fresh", gateway_proxy.AUTHORIZATION_HEADER
        )
        assert out["Authorization"] == "Bearer fresh"

    def test_strips_hop_by_hop_headers(self):
        handler = _FakeHandler(
            {"Host": "localhost:9", "Content-Length": "5", "Connection": "keep-alive"}
        )
        out = gateway_proxy.forwarded_request_headers(handler, "t")
        assert "Host" not in out
        assert "Content-Length" not in out
        assert "Connection" not in out

    def test_extra_strip_removes_named_headers(self):
        handler = _FakeHandler({"Databricks-Model-Provider-Service": "cat.s.mps", "Keep": "me"})
        out = gateway_proxy.forwarded_request_headers(
            handler, "t", extra_strip=frozenset({"databricks-model-provider-service"})
        )
        assert "Databricks-Model-Provider-Service" not in out
        assert out["Keep"] == "me"

    def test_databricks_route_swaps_authorization_and_drops_relay_headers(self):
        # OSS path: the Databricks token replaces the caller's OAuth in Authorization, and
        # the swap + MPS headers are dropped so the gateway serves the model directly.
        handler = _FakeHandler(
            {
                "Authorization": "Bearer anthropic-oauth",
                "X-Databricks-AI-Gateway-Token": "Bearer stale-swap",
                "Databricks-Model-Provider-Service": "cat.s.relayed_mps",
            }
        )
        out = gateway_proxy.forwarded_request_headers(
            handler,
            "dbx-token",
            gateway_proxy.AUTHORIZATION_HEADER,
            extra_strip=gateway_proxy._DATABRICKS_ROUTE_STRIP,
        )
        assert out["Authorization"] == "Bearer dbx-token"
        assert "X-Databricks-AI-Gateway-Token" not in out
        assert "Databricks-Model-Provider-Service" not in out


class TestIsDatabricksRoutedModel:
    def test_namespace_qualified_ids_route_to_databricks(self):
        for model in (
            "system.ai.claude-opus-4-8",
            "system.ai.gpt-oss-120b",
            "my_catalog.my_schema.my_model",
            "databricks-meta-llama-3-3-70b-instruct",
        ):
            assert gateway_proxy.is_databricks_routed_model(model), model

    def test_bare_anthropic_ids_relay(self):
        for model in ("claude-opus-4-1", "claude-sonnet-4-5", "claude-3-7-sonnet-20250219"):
            assert not gateway_proxy.is_databricks_routed_model(model), model

    def test_missing_model_relays(self):
        assert not gateway_proxy.is_databricks_routed_model(None)
        assert not gateway_proxy.is_databricks_routed_model("")


class TestIsUcModelService:
    def test_three_part_names_are_model_services(self):
        for model in ("my_catalog.my_schema.my_model", "main.default.claude_seat_fallback"):
            assert gateway_proxy.is_uc_model_service(model), model

    def test_databricks_hosted_ids_are_not_model_services(self):
        for model in (
            "system.ai.claude-opus-4-8",
            "system.ai.gpt-oss-120b",
            "databricks-meta-llama-3-3-70b-instruct",
        ):
            assert not gateway_proxy.is_uc_model_service(model), model

    def test_bare_and_missing_ids_are_not_model_services(self):
        for model in ("claude-opus-4-1", "claude-3-7-sonnet-20250219", "a.b", "", None):
            assert not gateway_proxy.is_uc_model_service(model), model


class TestRequestModel:
    def test_extracts_model_from_json_body(self):
        assert gateway_proxy._request_model(b'{"model": "system.ai.x", "n": 1}') == "system.ai.x"

    def test_none_for_missing_body(self):
        assert gateway_proxy._request_model(None) is None

    def test_none_for_invalid_json(self):
        assert gateway_proxy._request_model(b"not json") is None

    def test_none_for_non_object_or_non_string_model(self):
        assert gateway_proxy._request_model(b"[1, 2]") is None
        assert gateway_proxy._request_model(b'{"model": 5}') is None


class _FakeResponse:
    """Stand-in for httpx.Response exposing only what `_relay_response` reads."""

    def __init__(self, status_code: int, headers: dict[str, str], chunks):
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks
        self.chunk_sizes = []

    def iter_raw(self, chunk_size=None):
        self.chunk_sizes.append(chunk_size)
        yield from self._chunks


class _BrokenPipeWriter(io.RawIOBase):
    """A wfile stand-in that raises BrokenPipeError on write, mimicking a client
    (Claude Code) that closed the connection mid-response."""

    def write(self, _data):  # type: ignore[override]
        raise BrokenPipeError(32, "Broken pipe")


def _relay_handler(wfile, handler_class=gateway_proxy._ProxyHandler) -> gateway_proxy._ProxyHandler:
    # Bypass BaseHTTPRequestHandler.__init__ (which would service a socket);
    # we only exercise _relay_response's write path. Set the few attributes the
    # send_response/send_header machinery reads (normally populated by __init__).
    handler = object.__new__(handler_class)
    handler._metric_labels = {}
    handler._metric_bytes = 0
    handler._metric_disconnected = False
    handler._metric_error = None
    handler.wfile = wfile
    handler.request_version = "HTTP/1.1"
    handler.requestline = "POST /v1/messages HTTP/1.1"
    handler.command = "POST"
    handler._headers_buffer = []
    return handler


class TestRelayResponseClientDisconnect:
    def test_relay_swallows_broken_pipe_on_headers(self):
        # Client gone before headers flush: end_headers write raises BrokenPipe.
        handler = _relay_handler(_BrokenPipeWriter())
        resp = _FakeResponse(200, {}, [b'{"ok":true}'])
        # Must not raise — a dead client is a routine teardown, not an error.
        handler._relay_response(resp)

    def test_relay_swallows_connection_reset_mid_stream(self):
        # Headers flush ok, then the client resets while streaming body chunks.
        writes: list[bytes] = []

        class _ResetAfterHeaders(io.RawIOBase):
            def write(self, data):  # type: ignore[override]
                writes.append(bytes(data))
                if b"chunk" in bytes(data):
                    raise ConnectionResetError(54, "Connection reset by peer")
                return len(data)

            def flush(self):
                return None

        handler = _relay_handler(_ResetAfterHeaders())
        resp = _FakeResponse(200, {}, [b"chunk-of-sse-data"])
        handler._relay_response(resp)

    def test_relay_swallows_upstream_error_mid_stream(self):
        # Upstream drops mid-body after headers are already sent — we can't signal
        # a fresh error, so stop quietly rather than corrupt the response framing.
        class _Ok(io.RawIOBase):
            def write(self, data):  # type: ignore[override]
                return len(data)

            def flush(self):
                return None

        def _chunks():
            yield b"partial"
            raise httpx.ReadError("upstream dropped")

        handler = _relay_handler(_Ok())
        resp = _FakeResponse(200, {}, _chunks())
        handler._relay_response(resp)  # must not raise

    def test_relay_forwards_status_and_skips_hop_by_hop_headers(self):
        # A non-200 status (e.g. 429 rate limit) and content headers are relayed;
        # hop-by-hop framing headers are dropped.
        chunks_written: list[bytes] = []

        class _Collect(io.RawIOBase):
            def write(self, data):  # type: ignore[override]
                chunks_written.append(bytes(data))
                return len(data)

            def flush(self):
                return None

        handler = _relay_handler(_Collect())
        resp = _FakeResponse(
            429,
            {"Content-Type": "application/json", "Transfer-Encoding": "chunked"},
            [b'{"type":"error"}'],
        )
        handler._relay_response(resp)
        blob = b"".join(chunks_written)
        assert b"429" in blob
        assert b"Content-Type: application/json" in blob
        assert b"Transfer-Encoding" not in blob  # hop-by-hop, stripped
        assert resp.chunk_sizes == [None]  # relay each upstream SSE/network chunk immediately


class TestJwtExp:
    def test_extracts_exp(self):
        assert gateway_proxy._jwt_exp(_make_jwt(1234567890.0)) == 1234567890.0

    def test_none_on_missing_exp(self):
        assert gateway_proxy._jwt_exp(_make_jwt(None)) is None

    def test_none_on_garbage(self):
        assert gateway_proxy._jwt_exp("not-a-jwt") is None


def _fake_token_provider(exp_offsets, delay=0.0):
    """Build a ``token_provider(force)`` that hands out JWTs whose exp is now+offset,
    one per successive mint (last offset repeats), recording each force flag. Set
    ``state['raise'] = True`` to make subsequent mints fail."""
    state = {"i": 0, "forces": [], "raise": False}

    def provider(force_refresh=False):
        if delay:
            time.sleep(delay)
        if state["raise"]:
            raise RuntimeError("mint failed")
        off = exp_offsets[min(state["i"], len(exp_offsets) - 1)]
        state["i"] += 1
        state["forces"].append(force_refresh)
        return _make_jwt(time.time() + off)

    return state, provider


class TestTokenCache:
    def test_initial_mint_preserves_default_nonforce_refresh(self):
        state, provider = _fake_token_provider([5000])
        gateway_proxy.TokenCache(provider)
        assert state["forces"] == [False]

    def test_fresh_token_is_not_refreshed(self):
        state, provider = _fake_token_provider([5000])
        cache = gateway_proxy.TokenCache(provider)
        _ = cache.token
        _ = cache.token
        assert state["forces"] == [False]  # no extra mint while fresh

    def test_near_expiry_preserves_default_nonforce_refresh(self):
        state, provider = _fake_token_provider([100, 5000])
        cache = gateway_proxy.TokenCache(provider)
        _ = cache.token
        assert state["forces"] == [False, False]
        _ = cache.token  # now fresh again
        assert state["forces"] == [False, False]

    def test_near_expiry_can_force_refresh(self):
        state, provider = _fake_token_provider([100, 5000])
        cache = gateway_proxy.TokenCache(provider, force_refresh_near_expiry=True)
        _ = cache.token
        assert state["forces"] == [True, True]

    def test_refresh_is_single_flighted(self):
        # A burst of concurrent requests at the expiry boundary must trigger ONE
        # refresh, not a thundering herd on the shared token cache.
        state, provider = _fake_token_provider([100, 5000], delay=0.05)
        cache = gateway_proxy.TokenCache(provider, force_refresh_near_expiry=True)
        threads = [threading.Thread(target=lambda: cache.token) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # 1 forced init + exactly 1 forced refresh shared by all 10 readers.
        assert state["forces"] == [True, True]

    def test_ensure_fresh_keeps_token_when_refresh_fails(self):
        state, provider = _fake_token_provider([5000])
        cache = gateway_proxy.TokenCache(provider)
        good = cache.token

        state["raise"] = True  # subsequent mints fail
        # Force staleness so _ensure_fresh attempts a refresh, which now fails.
        cache._expiry = time.time()
        assert cache.token == good  # last good token retained, no exception

    def test_failed_rejection_refresh_remains_retryable(self):
        state, provider = _fake_token_provider([5000])
        cache = gateway_proxy.TokenCache(provider)
        original = cache.token_snapshot()
        state["raise"] = True
        with pytest.raises(RuntimeError, match="mint failed"):
            cache.refresh(rejected_generation=original[1])
        assert cache.token_snapshot() == original
        state["raise"] = False
        cache.refresh(rejected_generation=original[1])
        assert cache.token_snapshot()[1] == original[1] + 1
        assert state["forces"] == [False, True]


class _FakeResp:
    def __init__(self, status: int, body: bytes = b"", headers: dict | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.read_called = False

    def read(self):
        self.read_called = True
        return self._body

    def iter_raw(self, _n=None):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class _FakeClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.sent_tokens: list[str | None] = []
        self.sent_headers: list[dict] = []

    def stream(self, _method, _url, headers, content, extensions=None):
        self.sent_tokens.append(headers.get(gateway_proxy.AI_GATEWAY_TOKEN_HEADER))
        self.sent_headers.append(headers)
        return self._responses.pop(0)


class _FakeCache:
    def __init__(self):
        self._t = "Bearer-tok1"
        self.refreshed = 0

    @property
    def token(self):
        return self._t.replace("Bearer-", "")

    def token_snapshot(self):
        return self.token, self.refreshed

    def refresh(self, *, rejected_generation=None):
        self.refreshed += 1
        self._t = "Bearer-tok2"


class _RefreshFailsCache:
    """A cache whose forced refresh raises, mimicking a dead Databricks OAuth
    session that can't be re-minted non-interactively."""

    def __init__(self):
        self.refreshed = 0

    @property
    def token(self):
        return "tok1"

    def token_snapshot(self):
        return self.token, self.refreshed

    def refresh(self, *, rejected_generation=None):
        self.refreshed += 1
        raise RuntimeError("mint failed")


def _handle_handler(client, cache, wfile) -> gateway_proxy._ProxyHandler:
    h = object.__new__(gateway_proxy._ProxyHandler)
    h.client = client
    h.cache = cache
    h.headers = {}
    h.rfile = io.BytesIO(b"")
    h.path = "/v1/messages"
    h.command = "POST"
    h.wfile = wfile
    h.request_version = "HTTP/1.1"
    h.requestline = "POST /v1/messages HTTP/1.1"
    h._headers_buffer = []
    return h


class _Collect(io.RawIOBase):
    def __init__(self):
        self.data = bytearray()

    def write(self, b):  # type: ignore[override]
        self.data += bytes(b)
        return len(b)

    def flush(self):
        return None


class TestRetryOn401:
    @pytest.mark.parametrize("status", [401, 403])
    @pytest.mark.parametrize("same_token", [False, True])
    def test_concurrent_rejections_share_one_refresh(self, status, same_token):
        forces = []

        def provider(force):
            forces.append(force)
            return "tok1" if same_token or not force else "tok2"

        cache = gateway_proxy.TokenCache(provider)
        barrier = threading.Barrier(8, timeout=10)

        class RejectedClient(_FakeClient):
            def stream(self, *args, **kwargs):
                response = super().stream(*args, **kwargs)
                if len(self.sent_tokens) == 1:
                    barrier.wait()
                return response

        clients = [RejectedClient([_FakeResp(status), _FakeResp(200, b"ok")]) for _ in range(8)]
        outputs = [_Collect() for _ in clients]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [
                pool.submit(_handle_handler(client, cache, output)._handle)
                for client, output in zip(clients, outputs, strict=True)
            ]
            for future in futures:
                future.result(timeout=10)
        assert forces == [False, True]
        for client, output in zip(clients, outputs, strict=True):
            assert client.sent_tokens == [
                "Bearer tok1",
                "Bearer tok1" if same_token else "Bearer tok2",
            ]
            assert bytes(output.data).endswith(b"ok")

    def test_delayed_rejection_uses_already_refreshed_token(self):
        forces = []

        def provider(force):
            forces.append(force)
            return "tok2" if force else "tok1"

        cache = gateway_proxy.TokenCache(provider)

        class DelayedRejection(_FakeClient):
            def stream(self, *args, **kwargs):
                response = super().stream(*args, **kwargs)
                if len(self.sent_tokens) == 1:
                    cache.refresh()
                return response

        client = DelayedRejection([_FakeResp(401), _FakeResp(200, b"ok")])
        output = _Collect()
        _handle_handler(client, cache, output)._handle()
        assert forces == [False, True]
        assert client.sent_tokens == ["Bearer tok1", "Bearer tok2"]
        assert bytes(output.data).endswith(b"ok")

    @pytest.mark.parametrize("background_rotates", [False, True])
    def test_nonforced_lookup_only_supersedes_a_rejection_if_token_changes(
        self, background_rotates
    ):
        forces = []

        def provider(force):
            forces.append(force)
            return "tok2" if force or (background_rotates and len(forces) > 1) else "tok1"

        cache = gateway_proxy.TokenCache(provider)

        class BackgroundRefreshClient(_FakeClient):
            def stream(self, *args, **kwargs):
                response = super().stream(*args, **kwargs)
                if len(self.sent_tokens) == 1:
                    cache._expiry = 0
                    assert cache.token == ("tok2" if background_rotates else "tok1")
                return response

        client = BackgroundRefreshClient([_FakeResp(401), _FakeResp(200, b"ok")])
        output = _Collect()
        _handle_handler(client, cache, output)._handle()
        assert forces == ([False, False] if background_rotates else [False, False, True])
        assert client.sent_tokens == ["Bearer tok1", "Bearer tok2"]
        assert bytes(output.data).endswith(b"ok")

    def test_401_forces_refresh_and_retries(self):
        # A stale swap token yields 401; the proxy force-refreshes and retries,
        # this time succeeding, so Claude Code never sees the 401.
        client = _FakeClient([_FakeResp(401, b'{"e":1}'), _FakeResp(200, b"ok")])
        cache = _FakeCache()
        out = _Collect()
        _handle_handler(client, cache, out)._handle()
        assert cache.refreshed == 1
        assert client.sent_tokens == ["Bearer tok1", "Bearer tok2"]  # retried with fresh token
        assert b"200" in bytes(out.data)
        assert b"ok" in bytes(out.data)

    def test_persistent_401_is_relayed(self):
        # If the retry also 401s, it's genuinely the Anthropic layer — relay it so
        # Claude Code re-auths Anthropic (correct), rather than looping forever.
        client = _FakeClient([_FakeResp(401, b"a"), _FakeResp(401, b"b")])
        cache = _FakeCache()
        out = _Collect()
        _handle_handler(client, cache, out)._handle()
        assert cache.refreshed == 1
        assert b"401" in bytes(out.data)

    def test_success_first_try_does_not_refresh(self):
        client = _FakeClient([_FakeResp(200, b"hi")])
        cache = _FakeCache()
        out = _Collect()
        _handle_handler(client, cache, out)._handle()
        assert cache.refreshed == 0
        assert client.sent_tokens == ["Bearer tok1"]
        assert b"hi" in bytes(out.data)

    def test_failed_refresh_surfaces_reauth_hint(self, capsys):
        # When the forced refresh itself fails (the Databricks OAuth session is
        # dead, not just the access token), the user must be told to run
        # `databricks auth login` rather than left with a bare 401 that reads as
        # an Anthropic `/login` prompt. We still retry + relay whatever comes.
        client = _FakeClient([_FakeResp(401, b"a"), _FakeResp(401, b"b")])
        cache = _RefreshFailsCache()
        out = _Collect()
        _handle_handler(client, cache, out)._handle()
        assert cache.refreshed == 1  # a refresh was attempted
        assert "databricks auth login" in capsys.readouterr().err
        assert b"401" in bytes(out.data)  # the response is still relayed


class TestStartProxyPortFallback:
    def test_loopback_server_keeps_reuse_only_on_posix(self):
        assert gateway_proxy._LoopbackHTTPServer.allow_reuse_address is (
            gateway_proxy.ThreadingHTTPServer.allow_reuse_address and os.name != "nt"
        )


def _relayed_oss_handler(
    client, cache, wfile, *, headers, body, routes_to_subscription_relay=None
) -> gateway_proxy._ProxyHandler:
    h = object.__new__(gateway_proxy._RelayProxyHandler)
    h.routes_to_subscription_relay = routes_to_subscription_relay
    h.client = client
    h.cache = cache
    h.token_header = gateway_proxy.AI_GATEWAY_TOKEN_HEADER
    hdrs = dict(headers)
    hdrs["Content-Length"] = str(len(body))
    h.headers = hdrs
    h.rfile = io.BytesIO(body)
    h.path = "/v1/messages"
    h.command = "POST"
    h.wfile = wfile
    h.request_version = "HTTP/1.1"
    h.requestline = "POST /v1/messages HTTP/1.1"
    h._headers_buffer = []
    return h


class TestRelayedOssRouting:
    _CLIENT_HEADERS = {
        "Authorization": "Bearer anthropic-oauth",
        "Databricks-Model-Provider-Service": "cat.s.relayed_mps",
    }

    def test_databricks_model_routes_to_gateway_auth(self):
        # A Databricks-hosted model with relayed OSS-routing on: the gateway token
        # replaces the OAuth in Authorization, and the swap + MPS headers are dropped.
        client = _FakeClient([_FakeResp(200, b"ok")])
        _relayed_oss_handler(
            client,
            _FakeCache(),
            _Collect(),
            headers=self._CLIENT_HEADERS,
            body=b'{"model": "system.ai.gpt-oss-120b"}',
        )._handle()
        sent = client.sent_headers[0]
        assert sent["Authorization"] == "Bearer tok1"
        assert gateway_proxy.AI_GATEWAY_TOKEN_HEADER not in sent
        assert "Databricks-Model-Provider-Service" not in sent

    def test_relayed_model_keeps_oauth_passthrough(self):
        # A subscription model still relays: the OAuth is untouched, the swap header
        # carries the Databricks token, and the MPS header is preserved.
        client = _FakeClient([_FakeResp(200, b"ok")])
        _relayed_oss_handler(
            client,
            _FakeCache(),
            _Collect(),
            headers=self._CLIENT_HEADERS,
            body=b'{"model": "claude-opus-4-1"}',
        )._handle()
        sent = client.sent_headers[0]
        assert sent["Authorization"] == "Bearer anthropic-oauth"
        assert sent[gateway_proxy.AI_GATEWAY_TOKEN_HEADER] == "Bearer tok1"
        assert sent["Databricks-Model-Provider-Service"] == "cat.s.relayed_mps"


class TestRelayedModelServiceRouting:
    @pytest.mark.parametrize(
        "model",
        [
            "my_catalog.my_schema.claude_seat_fallback",
            "my_catalog.my_schema.relayed_mps.claude-haiku-4-5",
        ],
    )
    def test_relay_backed_model_service_keeps_oauth_and_swap_without_mps(self, model):
        # A UC model service that routes to a relayed provider: the OAuth stays in
        # Authorization, the swap header carries the Databricks token, and the MPS header
        # is dropped so the service's own routing chooses the destination.
        asked: list[tuple[str, str]] = []
        client = _FakeClient([_FakeResp(200, b"ok")])
        _relayed_oss_handler(
            client,
            _FakeCache(),
            _Collect(),
            headers=TestRelayedOssRouting._CLIENT_HEADERS,
            body=json.dumps({"model": model}).encode(),
            routes_to_subscription_relay=lambda model, token: asked.append((model, token)) or True,
        )._handle()
        sent = client.sent_headers[0]
        assert asked == [(model, "tok1")]
        assert sent["Authorization"] == "Bearer anthropic-oauth"
        assert sent[gateway_proxy.AI_GATEWAY_TOKEN_HEADER] == "Bearer tok1"
        assert "Databricks-Model-Provider-Service" not in sent

    @pytest.mark.parametrize("routes_to_subscription_relay", [None, lambda _m, _t: False])
    def test_model_service_not_backed_by_a_relay_routes_to_gateway_auth(
        self, routes_to_subscription_relay
    ):
        # The gateway rejects a relayed request to a non-relayed MPS, so a service backed by an
        # api-key MPS (or one whose lookup failed) takes the gateway-auth path.
        client = _FakeClient([_FakeResp(200, b"ok")])
        _relayed_oss_handler(
            client,
            _FakeCache(),
            _Collect(),
            headers=TestRelayedOssRouting._CLIENT_HEADERS,
            body=b'{"model": "my_catalog.my_schema.api_key_claude"}',
            routes_to_subscription_relay=routes_to_subscription_relay,
        )._handle()
        sent = client.sent_headers[0]
        assert sent["Authorization"] == "Bearer tok1"
        assert gateway_proxy.AI_GATEWAY_TOKEN_HEADER not in sent
        assert "Databricks-Model-Provider-Service" not in sent

    def test_hosted_and_bare_models_skip_the_relay_lookup(self):
        def no_lookup(_model, _token):
            pytest.fail("only UC model services are looked up")

        for model in (b"system.ai.claude-opus-4-8", b"claude-sonnet-4-5"):
            client = _FakeClient([_FakeResp(200, b"ok")])
            _relayed_oss_handler(
                client,
                _FakeCache(),
                _Collect(),
                headers=TestRelayedOssRouting._CLIENT_HEADERS,
                body=b'{"model": "' + model + b'"}',
                routes_to_subscription_relay=no_lookup,
            )._handle()


class _SlowUpstream:
    """A loopback gateway that waits `delay_s` before answering with `status`/`body`."""

    def __init__(self, delay_s: float, status: int = 200, body: bytes = b'data: {"ok": 1}\n\n'):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        outer = self
        self.requests = 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                return

            def do_POST(self):
                outer.requests += 1
                self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                time.sleep(delay_s)
                self.send_response(status)
                self.send_header(
                    "Content-Type", "text/event-stream" if status == 200 else "application/json"
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _proxy_to(upstream: _SlowUpstream, **kwargs):
    server, cache, client = gateway_proxy.start_gateway_auth_proxy(
        upstream.url,
        lambda _force: "tok",
        session_secret="secret",
        added_headers={},
        sign_in_hint="sign in",
        allowed_path_prefixes=("/ai-gateway/gemini/",),
        **kwargs,
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, cache, client


_STREAM_PATH = "/ai-gateway/gemini/v1beta/models/m:streamGenerateContent?alt=sse"


def _post(server, path=_STREAM_PATH):
    conn = socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=10)
    body = b"{}"
    conn.sendall(
        f"POST {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer secret\r\n"
        f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body
    )
    started = time.monotonic()
    first = conn.recv(65536)
    headers_after = time.monotonic() - started
    rest = bytearray(first)
    while chunk := conn.recv(65536):
        rest += chunk
    conn.close()
    return headers_after, bytes(rest)


class TestEarlyStreamHeaders:
    def _run(self, upstream, **kwargs):
        server, cache, client = _proxy_to(upstream, **kwargs)
        try:
            return _post(server)
        finally:
            server.shutdown()
            server.server_close()
            cache.stop()
            client.close()
            upstream.close()

    def test_slow_upstream_gets_early_200_and_keepalives_then_the_stream(self):
        upstream = _SlowUpstream(delay_s=1.2)
        headers_after, raw = self._run(upstream, early_headers_after_s=0.3, early_keepalive_s=0.2)
        assert headers_after < 0.9
        assert raw.startswith(b"HTTP/1.")
        assert b" 200 " in raw.split(b"\r\n", 1)[0]
        assert b"text/event-stream" in raw
        assert b": keepalive" in raw
        assert raw.endswith(b'data: {"ok": 1}\n\n')
        assert upstream.requests == 1

    def test_upstream_error_after_early_headers_is_an_in_stream_error(self):
        body = json.dumps(
            {"error": {"code": 429, "message": "slow down", "status": "RESOURCE_EXHAUSTED"}}
        ).encode()
        upstream = _SlowUpstream(delay_s=1.0, status=429, body=body)
        _, raw = self._run(upstream, early_headers_after_s=0.3, early_keepalive_s=0.2)
        assert b" 200 " in raw.split(b"\r\n", 1)[0]
        assert b'data: {"error": {"code": 429, "message": "slow down"' in raw

    def test_fast_upstream_keeps_its_real_status(self):
        body = b'{"error": {"code": 429, "message": "slow down"}}'
        upstream = _SlowUpstream(delay_s=0, status=429, body=body)
        _, raw = self._run(upstream, early_headers_after_s=5.0)
        assert b" 429 " in raw.split(b"\r\n", 1)[0]
        assert b": keepalive" not in raw

    def test_disabled_by_default_waits_for_upstream_headers(self):
        upstream = _SlowUpstream(delay_s=0.8)
        headers_after, raw = self._run(upstream)
        assert headers_after >= 0.7
        assert b": keepalive" not in raw

    def test_only_sse_stream_requests_are_eligible(self):
        upstream = _SlowUpstream(delay_s=0.8)
        server, cache, client = _proxy_to(
            upstream, early_headers_after_s=0.2, early_keepalive_s=0.2
        )
        try:
            headers_after, raw = _post(
                server, "/ai-gateway/gemini/v1beta/models/m:streamGenerateContent"
            )
        finally:
            server.shutdown()
            server.server_close()
            cache.stop()
            client.close()
            upstream.close()
        assert headers_after >= 0.7
        assert b": keepalive" not in raw
