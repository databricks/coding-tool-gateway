"""Claude launch token sharing across startup consumers."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from databricks.sdk import oauth

from ucode import custom_oauth, gateway_proxy
from ucode.agents import LaunchOptions, claude
from ucode.databricks import AnthropicModelCatalog, RelayLookup
from ucode.smart_routing import v2


@pytest.fixture
def oidc_server(monkeypatch):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            paths.append(self.path)
            body = json.dumps(
                {
                    "authorization_endpoint": "http://127.0.0.1/authorize",
                    "token_endpoint": "http://127.0.0.1/token",
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    try:
        yield f"http://127.0.0.1:{server.server_port}", paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("routing_on", [False, True], ids=["off", "on"])
@pytest.mark.parametrize(
    "mode", ["gateway", "custom-cli", "custom-sdk", "relay", "sdk-relay", "token-free"]
)
def test_claude_startup_acquires_one_token_or_none(
    oidc_server, tmp_path, monkeypatch, mode, routing_on
):
    workspace, oidc_paths = oidc_server
    state = {"workspace": workspace, "profile": "ordinary"}
    custom = mode in {"custom-cli", "custom-sdk", "sdk-relay", "token-free"}
    relayed = mode in {"relay", "sdk-relay"}
    if custom:
        state["custom_oauth"] = {
            "client_id": "fixture-client",
            "redirect_url": "http://localhost:8020",
            "scopes": ["offline_access", "all-apis"],
            "profile": "custom-profile",
        }
    if relayed:
        state.update(claude_relayed=True, relayed_proxy_port=12345)
    if mode in {"custom-cli", "token-free"}:
        monkeypatch.setenv("ENABLE_CUSTOM_OAUTH_FROM_CLI", "1")
    else:
        monkeypatch.delenv("ENABLE_CUSTOM_OAUTH_FROM_CLI", raising=False)
    monkeypatch.setenv(claude.GATEWAY_MODEL_DISCOVERY_ENV_VAR, "0" if mode == "token-free" else "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ENABLE_SMART_ROUTING_SUBAGENT_ONLY", "1")
    monkeypatch.setenv("OAUTH_TOKEN", "inherited-token")
    for key in (v2.SESSION_ENV_VAR, v2.SESSION_PYTHON_ENV_VAR):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(claude, "CLAUDE_USER_SETTINGS_PATH", tmp_path / "user.json")
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: None)
    monkeypatch.setattr(claude, "_resolve_launch_binary", lambda binary: binary)
    monkeypatch.setattr(claude, "ensure_hooks_modules_gate", lambda: None)
    monkeypatch.setattr(claude, "_warn_if_launch_headers_dropped", lambda: None)
    monkeypatch.setattr(claude, "_configure_gpt_cache_boundary", lambda _state: None)
    monkeypatch.setattr(claude, "_ensure_subscription_login", lambda: None)
    monkeypatch.setattr(v2, "APP_DIR", tmp_path / "app")
    monkeypatch.setattr(v2.route_validation, "is_route_validation_enabled", lambda _env: False)
    catalog = AnthropicModelCatalog(
        model_ids=["system.ai.claude-sonnet-5"],
        model_id_to_display_name={"system.ai.claude-sonnet-5": "Sonnet"},
    )
    monkeypatch.setattr(v2, "_model_picker_catalog", lambda **_kw: catalog)
    fetch = Mock(return_value=([{"id": "system.ai.claude-sonnet-5"}], None))
    monkeypatch.setattr(claude, "fetch_anthropic_gateway_models", fetch)
    cli_token = Mock(return_value="cli-token")
    monkeypatch.setattr(claude, "get_databricks_token", cli_token)
    monkeypatch.setattr(custom_oauth, "get_databricks_token", cli_token)
    sdk_value = oauth.Token(access_token="sdk-token", token_type="Bearer", refresh_token="refresh")
    credentials = SimpleNamespace(token=lambda: sdk_value, refresh=Mock(return_value=sdk_value))
    sdk_cache = SimpleNamespace(
        filename=str(tmp_path / "oauth" / "credentials.json"),
        load=Mock(return_value=credentials),
        save=Mock(),
    )
    monkeypatch.setattr(oauth, "TokenCache", lambda **_kw: sdk_cache)
    relay_tokens = []
    relay_providers = []

    def start_relay(_workspace, token_provider, _port, **_kwargs):
        relay_tokens.append(token_provider(False))
        relay_providers.append(token_provider)
        return Mock(server_address=("127.0.0.1", 12345)), Mock(), Mock()

    monkeypatch.setattr(gateway_proxy, "start_relay_proxy", start_relay)
    child_environments = []

    def start_native(_argv, **kwargs):
        child_environments.append(dict(kwargs.get("env", os.environ)))
        return SimpleNamespace(wait=lambda: 0)

    monkeypatch.setattr(v2.subprocess_cross_os, "popen", start_native)
    with pytest.raises(SystemExit) as exc:
        claude.launch(
            state,
            [],
            options=LaunchOptions(
                launch_smart_routing=routing_on,
                prepare_session_routing=not routing_on,
            ),
        )
    assert exc.value.code == 0
    needs_token = mode != "token-free" or routing_on
    sdk_mode = mode in {"custom-sdk", "sdk-relay"}
    expected_cli_calls = int(needs_token and not sdk_mode)
    assert cli_token.call_count == expected_cli_calls
    assert len(oidc_paths) == int(sdk_mode)
    if oidc_paths:
        assert oidc_paths == ["/oidc/.well-known/oauth-authorization-server"]
    expected_token = "sdk-token" if sdk_mode else "cli-token"
    if mode != "token-free":
        assert fetch.call_args.args[:2] == (workspace, expected_token)
    else:
        fetch.assert_not_called()
    if relayed:
        assert relay_tokens == [expected_token]
        assert relay_providers[0](False) == expected_token
        assert relay_providers[0](True) == expected_token
        if sdk_mode:
            assert len(oidc_paths) == 3
            credentials.refresh.assert_called_once()
            cli_token.assert_not_called()
        else:
            assert [
                call.kwargs.get("force_refresh", False) for call in cli_token.call_args_list[1:]
            ] == [
                False,
                True,
            ]
    if not needs_token:
        assert os.environ["OAUTH_TOKEN"] == "inherited-token"
    if not routing_on and mode in {"relay", "sdk-relay", "custom-cli", "token-free"}:
        assert "OAUTH_TOKEN" not in child_environments[0]
    else:
        assert child_environments[0]["OAUTH_TOKEN"] == expected_token


def test_relay_classification_shares_startup_token(monkeypatch):
    state = {"workspace": "https://example.com", "claude_static_models": ["main.default.relay"]}
    fetch = Mock(return_value="token")
    monkeypatch.setattr(claude, "get_databricks_token", fetch)
    monkeypatch.setattr(claude, "model_service_relay_lookup", lambda *_a: RelayLookup.RELAYED)
    monkeypatch.setattr(claude, "_has_subscription_login", lambda: True)
    monkeypatch.setattr(claude, "_relay_blocking_managed_settings", lambda: [])
    provider = claude.startup_token_provider(state)
    assert claude.static_models_need_subscription_relay(state, startup_token=provider)
    assert provider() == "token"
    fetch.assert_called_once()


@pytest.mark.parametrize("fallback", [False, True], ids=["plain", "routing-fallback"])
def test_sdk_plain_and_fallback_reuse_custom_token(oidc_server, tmp_path, monkeypatch, fallback):
    workspace, oidc_paths = oidc_server
    state = {
        "workspace": workspace,
        "profile": "ordinary",
        "custom_oauth": {
            "client_id": "fixture-client",
            "redirect_url": "http://localhost:8020",
            "scopes": ["offline_access", "all-apis"],
            "profile": "custom-profile",
        },
    }
    monkeypatch.delenv("ENABLE_CUSTOM_OAUTH_FROM_CLI", raising=False)
    monkeypatch.delenv("OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(claude, "CLAUDE_USER_SETTINGS_PATH", tmp_path / "user.json")
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: None)
    monkeypatch.setattr(claude, "_resolve_launch_binary", lambda binary: binary)
    monkeypatch.setattr(claude, "ensure_hooks_modules_gate", lambda: None)
    monkeypatch.setattr(claude, "_warn_if_launch_headers_dropped", lambda: None)
    monkeypatch.setattr(claude, "_configure_gpt_cache_boundary", lambda _state: None)
    sdk_value = oauth.Token(access_token="sdk-token", token_type="Bearer", refresh_token="refresh")
    credentials = SimpleNamespace(token=lambda: sdk_value)
    sdk_cache = SimpleNamespace(
        filename=str(tmp_path / "oauth" / "credentials.json"),
        load=Mock(return_value=credentials),
        save=Mock(),
    )
    monkeypatch.setattr(oauth, "TokenCache", lambda **_kw: sdk_cache)
    cli_token = Mock(side_effect=AssertionError("CLI credentials must not replace SDK OAuth"))
    monkeypatch.setattr(claude, "get_databricks_token", cli_token)
    monkeypatch.setattr(custom_oauth, "get_databricks_token", cli_token)

    def refresh(_state, _catalog, *, startup_token):
        assert startup_token() == "sdk-token"
        return None

    monkeypatch.setattr(claude, "_refresh_gateway_models_cache", refresh)
    if fallback:

        def fail_setup(*_args, startup_token, **_kwargs):
            assert startup_token() == "sdk-token"
            raise v2.ClaudeRoutingSetupError("routing setup failed")

        monkeypatch.setattr(v2, "launch_claude", fail_setup)
    native = Mock()
    monkeypatch.setattr(claude, "exec_or_spawn", native)
    claude.launch(state, [], options=LaunchOptions(launch_smart_routing=fallback))
    native.assert_called_once()
    cli_token.assert_not_called()
    assert os.environ["OAUTH_TOKEN"] == "sdk-token"
    assert oidc_paths == ["/oidc/.well-known/oauth-authorization-server"]


def test_sdk_relay_classification_uses_custom_identity(monkeypatch):
    state = {
        "workspace": "https://example.com",
        "profile": "ordinary",
        "custom_oauth": {"client_id": "custom", "profile": "custom-profile"},
        "claude_static_models": ["main.default.relay"],
    }
    monkeypatch.delenv("ENABLE_CUSTOM_OAUTH_FROM_CLI", raising=False)
    sdk_token = Mock(return_value="sdk-token")
    cli_token = Mock(return_value="cli-token")
    seen = []
    monkeypatch.setattr(claude, "launch_token", sdk_token)
    monkeypatch.setattr(claude, "get_databricks_token", cli_token)
    monkeypatch.setattr(
        claude,
        "model_service_relay_lookup",
        lambda _workspace, token, _model: seen.append(token) or RelayLookup.RELAYED,
    )
    monkeypatch.setattr(claude, "_has_subscription_login", lambda: True)
    monkeypatch.setattr(claude, "_relay_blocking_managed_settings", lambda: [])
    provider = claude.startup_token_provider(state)
    assert claude.static_models_need_subscription_relay(state, startup_token=provider)
    assert provider() == "sdk-token"
    assert seen == ["sdk-token"]
    sdk_token.assert_called_once()
    cli_token.assert_not_called()


def test_invalid_custom_oauth_does_not_fall_back_to_cli(monkeypatch):
    state = {"workspace": "https://example.com", "custom_oauth": {}}
    cli_token = Mock(side_effect=AssertionError("must not use CLI credentials"))
    monkeypatch.setattr(claude, "get_databricks_token", cli_token)
    with pytest.raises(KeyError):
        claude.startup_token_provider(state)()
    cli_token.assert_not_called()


def test_startup_token_retries_after_failure_and_snapshots_identity(monkeypatch):
    state = {"workspace": "https://example.com", "profile": "first"}
    fetch = Mock(side_effect=[RuntimeError("temporarily unavailable"), "token"])
    monkeypatch.setattr(claude, "get_databricks_token", fetch)
    provider = claude.startup_token_provider(state)
    state["profile"] = "second"
    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        provider()
    assert provider() == provider() == "token"
    assert fetch.call_count == 2
    assert all(call.args == ("https://example.com", "first") for call in fetch.call_args_list)
