"""The GitHub Copilot app's seat relay, run as a real loopback server against a fake gateway."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import threading

import httpx
import pytest

from tests.test_copilot_relay import _Upstream
from ucode import copilot_app_relay

GITHUB_TOKEN = "gho_appcallertoken123"
DATABRICKS_TOKEN = "dbx-app-token-456"
MPS = "main.ai.copilot_seats"
COPILOT_HOST = "api.individual.githubcopilot.com"
_PROBE = copilot_app_relay.probe


@pytest.fixture(autouse=True)
def _real_probe(monkeypatch):
    monkeypatch.setattr(copilot_app_relay, "probe", _PROBE)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def gateway():
    upstream = _Upstream()
    yield upstream
    upstream.close()


def _config(gateway, port: int | None = None) -> copilot_app_relay.RelayConfig:
    return copilot_app_relay.new_config(gateway.base_url, "dev", MPS, port or _free_port())


@contextlib.contextmanager
def _relay(config, tmp_path, *, caller_allowed=lambda peer, port: True, token=None, **kwargs):
    server, cache, client = copilot_app_relay.start(
        config,
        token or (lambda force: DATABRICKS_TOKEN),
        headers={"x-databricks-use-coding-agent-mode": "true"},
        request_headers_adder=None,
        caller_allowed=caller_allowed,
        status_file=tmp_path / "status.json",
        copilot_host=lambda authorization: COPILOT_HOST,
        **kwargs,
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield httpx.Client(base_url=config.inference_url, trust_env=False)
    finally:
        cache.stop()
        server.shutdown()
        server.server_close()
        client.close()


def _post(client: httpx.Client, path: str) -> httpx.Response:
    return client.post(
        path,
        headers={"Authorization": f"Bearer {GITHUB_TOKEN}"},
        content=b'{"model":"auto","input":"hi"}',
    )


def test_relays_inference_to_the_gateway_with_both_credentials(gateway, tmp_path):
    config = _config(gateway)
    with _relay(config, tmp_path) as client:
        response = _post(client, "/responses")
    assert response.status_code == 200
    [request] = gateway.requests
    assert request["path"] == "/ai-gateway/openai/v1/responses"
    assert request["headers"]["authorization"] == f"Bearer {GITHUB_TOKEN}"
    assert request["headers"]["x-databricks-ai-gateway-token"] == f"Bearer {DATABRICKS_TOKEN}"
    assert request["headers"]["databricks-model-provider-service"] == MPS
    assert request["headers"]["x-databricks-github-copilot-api-host"] == COPILOT_HOST
    last = json.loads((tmp_path / "status.json").read_text())["last_turn"]
    assert (last["path"], last["status"]) == ("/ai-gateway/openai/v1/responses", 200)


@pytest.mark.parametrize(
    ("path", "upstream"),
    [
        ("/chat/completions", "/ai-gateway/openai/v1/chat/completions"),
        ("/v1/messages", "/ai-gateway/anthropic/v1/messages"),
    ],
)
def test_maps_each_inference_wire(gateway, tmp_path, path, upstream):
    with _relay(_config(gateway), tmp_path) as client:
        assert _post(client, path).status_code == 200
    assert [request["path"] for request in gateway.requests] == [upstream]


def test_refuses_a_websocket_so_the_runtime_falls_back_to_http(gateway, tmp_path):
    with _relay(_config(gateway), tmp_path) as client:
        response = client.get(
            "/responses",
            headers={
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Connection": "Upgrade",
                "Upgrade": "websocket",
            },
        )
    assert response.status_code == 426
    assert gateway.requests == []


def test_lists_no_models_of_its_own(gateway, tmp_path):
    with _relay(_config(gateway), tmp_path) as client:
        response = client.get("/v1/models", headers={"Authorization": f"Bearer {GITHUB_TOKEN}"})
    assert response.status_code == 200
    assert response.json() == {"object": "list", "data": []}
    assert gateway.requests == []


def test_serves_only_its_own_user(gateway, tmp_path):
    seen: list[tuple[int, int]] = []

    def other_user(peer: int, port: int) -> bool:
        seen.append((peer, port))
        return False

    config = _config(gateway)
    with _relay(config, tmp_path, caller_allowed=other_user) as client:
        response = _post(client, "/responses")
    assert response.status_code == 400
    assert "another user's Unity Gateway relay" in response.json()["error"]["message"]
    assert gateway.requests == []
    assert seen and seen[0][1] == config.port


def test_needs_the_path_secret(gateway, tmp_path):
    config = _config(gateway)
    with _relay(config, tmp_path):
        response = httpx.post(
            f"http://127.0.0.1:{config.port}/wrong/responses",
            headers={"Authorization": f"Bearer {GITHUB_TOKEN}"},
            content=b"{}",
            trust_env=False,
        )
    assert response.status_code == 404
    assert gateway.requests == []


def test_a_refusal_answers_every_inference_call(gateway, tmp_path):
    config = _config(gateway)
    with _relay(config, tmp_path, refusal="ug is now configured for another workspace.") as client:
        response = _post(client, "/responses")
        assert copilot_app_relay.probe(config) == "ours"
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "ug is now configured for another workspace."
    assert gateway.requests == []


def test_a_failed_first_token_gives_the_sign_in_hint(gateway, tmp_path):
    def no_login(force: bool) -> str:
        raise RuntimeError("login expired")

    gateway._status = 401
    config = _config(gateway)
    with _relay(
        config, tmp_path, token=copilot_app_relay._first_token_may_fail(no_login)
    ) as client:
        response = _post(client, "/responses")
    assert response.status_code == 400
    assert "Databricks sign-in expired" in response.json()["error"]["message"]
    last = json.loads((tmp_path / "status.json").read_text())["last_turn"]
    assert last["status"] == "sign_in_failed"


def test_probe_tells_this_relay_from_another_program(gateway, tmp_path):
    config = _config(gateway)
    assert copilot_app_relay.probe(config) == "down"
    with _relay(config, tmp_path):
        assert copilot_app_relay.probe(config) == "ours"
        impostor = copilot_app_relay.RelayConfig(
            **{**config.__dict__, "probe_key": "someone-elses-key"}
        )
        assert copilot_app_relay.probe(impostor) == "other"


def test_a_taken_port_fails_to_start(gateway, tmp_path):
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        config = _config(gateway, holder.getsockname()[1])
        with pytest.raises(OSError):
            with _relay(config, tmp_path):
                pass
        assert copilot_app_relay.probe(config, timeout=0.5) == "other"


def test_config_round_trips_privately_and_keeps_its_secrets(gateway, tmp_path):
    path = tmp_path / "relay.json"
    first = _config(gateway)
    copilot_app_relay.save_config(first, path)
    assert copilot_app_relay.load_config(path) == first
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    moved = copilot_app_relay.new_config(first.workspace, "dev", MPS, first.port + 1, first)
    assert (moved.secret, moved.probe_key) == (first.secret, first.probe_key)
    assert moved.inference_url == f"http://127.0.0.1:{first.port + 1}/{first.secret}"


@pytest.mark.parametrize("value", ["80", "abc", "70000"])
def test_rejects_a_bad_port_setting(monkeypatch, value):
    monkeypatch.setenv(copilot_app_relay.PORT_ENV, value)
    with pytest.raises(RuntimeError, match=copilot_app_relay.PORT_ENV):
        copilot_app_relay.configured_port()


def test_port_setting_defaults_and_overrides(monkeypatch):
    monkeypatch.delenv(copilot_app_relay.PORT_ENV, raising=False)
    assert copilot_app_relay.configured_port() == copilot_app_relay.DEFAULT_PORT
    monkeypatch.setenv(copilot_app_relay.PORT_ENV, "50123")
    assert copilot_app_relay.configured_port() == 50123


class TestServe:
    @pytest.fixture
    def started(self, monkeypatch):
        calls: list[dict] = []

        class _Server:
            def serve_forever(self):
                return None

        def start(config, token_provider, **kwargs):
            calls.append({"config": config, **kwargs})
            return _Server(), None, None

        monkeypatch.setattr(copilot_app_relay, "start", start)
        monkeypatch.setattr("ucode.databricks.apply_pat_environment", lambda state: None)
        return calls

    def _save(self, workspace="https://a.cloud.databricks.com", profile="dev"):
        config = copilot_app_relay.new_config(workspace, profile, MPS, _free_port())
        copilot_app_relay.save_config(config)
        return config

    def test_serves_this_users_connections_for_the_saved_workspace(self, started, monkeypatch):
        from ucode.os_compatibility.loopback_peer_cross_os import same_user

        config = self._save()
        monkeypatch.setattr(
            "ucode.state.load_state", lambda: {"workspace": config.workspace, "profile": "dev"}
        )
        pinned = []
        monkeypatch.setattr("ucode.workspace.pin", lambda host, wsid: pinned.append((host, wsid)))

        copilot_app_relay.serve("123")

        [call] = started
        assert call["config"] == config
        assert call["refusal"] is None
        assert call["caller_allowed"] is same_user
        assert pinned == [(config.workspace, "123")]

    def test_refuses_once_ug_is_configured_for_another_workspace(self, started, monkeypatch):
        self._save()
        monkeypatch.setattr(
            "ucode.state.load_state",
            lambda: {"workspace": "https://b.cloud.databricks.com", "profile": "dev"},
        )

        copilot_app_relay.serve()

        assert "configured for another workspace" in started[0]["refusal"]

    def test_needs_a_config(self, started):
        with pytest.raises(RuntimeError, match="ug configure --agents copilot"):
            copilot_app_relay.serve()
