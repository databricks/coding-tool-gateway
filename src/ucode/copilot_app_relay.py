"""The seat relay for the GitHub Copilot desktop app's own GitHub Copilot models.

From Copilot runtime 1.0.119 the app refuses the plugin's redirect of its Copilot API calls. The
runtime instead sends its built-in inference (chat completions, responses and Anthropic messages)
to the admin-managed ``copilotInferenceUrl``, which ug points at this relay:
``http://127.0.0.1:<port>/<path secret>``. The relay is ug's Copilot seat relay
(:mod:`ucode.copilot_relay`) on a fixed port, run by ug's login service, so it is up before the
app's first turn: the runtime doesn't fall back to GitHub when nothing answers there.

The managed settings file is machine-wide and readable by every local user, so the path secret
keeps out only browsers and blind callers. The relay serves only connections from processes of the
user who runs it; another local user's Copilot gets a 400 that says so, never this user's
Databricks token. ``ug status`` checks that the port is held by this relay, not another program,
with a challenge only the relay's private ``probe_key`` answers.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import parse_qs

import httpx

from ucode import config_io, copilot_relay
from ucode.config_io import atomic_write_json
from ucode.constants import LOOPBACK_HOST
from ucode.login_service import LoginService

SERVICE = LoginService(
    label="com.databricks.ug-copilot-app-relay", unit="ug-copilot-app-relay.service"
)


def config_path() -> Path:
    return config_io.APP_DIR / "copilot-app-relay.json"


def status_path() -> Path:
    return config_io.APP_DIR / "copilot-app-relay-status.json"


DEFAULT_PORT = 47615
PORT_ENV = "UG_COPILOT_APP_RELAY_PORT"
# Below the path secret: ``GET`` with ``?nonce=`` answers the nonce's HMAC under ``probe_key``.
PROBE_PATH = "/ug-relay"
_MODELS_CALL = ("GET", "/v1/models")
# The saved state a relay's token and headers come from.
STATE_KEYS = ("workspace_id", "use_pat", "custom_oauth", "copilot_http_headers")
_OTHER_USER_MESSAGE = (
    "This machine's GitHub Copilot inference goes through another user's Unity Gateway relay, "
    "which serves only that user. Ask your administrator to remove copilotInferenceUrl from "
    "GitHub Copilot's managed settings, or use this machine with that user's account."
)

# "stale": this user's relay, running another ug version.
ProbeResult = Literal["ours", "stale", "other", "down"]


@dataclass(frozen=True)
class RelayConfig:
    workspace: str
    profile: str | None
    provider_service: str
    port: int
    secret: str
    probe_key: str
    # What the relay authenticates with, saved at configure: the relay serves the app's setup even
    # after ug is configured for another workspace.
    state: dict[str, Any] = field(default_factory=dict)
    # The configuring shell's Databricks, proxy and TLS settings, which a logon task can't carry.
    env: dict[str, str] = field(default_factory=dict)

    @property
    def inference_url(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}/{self.secret}"


def new_config(
    workspace: str,
    profile: str | None,
    provider_service: str,
    port: int,
    previous: RelayConfig | None = None,
    env: dict[str, str] | None = None,
    state: dict[str, Any] | None = None,
) -> RelayConfig:
    """A config for these settings, keeping ``previous``'s secrets so the managed URL only changes
    with the port."""
    return RelayConfig(
        workspace=workspace,
        profile=profile,
        provider_service=provider_service,
        port=port,
        secret=previous.secret if previous else secrets.token_urlsafe(24),
        probe_key=previous.probe_key if previous else secrets.token_urlsafe(32),
        state={name: value for name, value in (state or {}).items() if name in STATE_KEYS},
        env=dict(env or {}),
    )


def load_config(path: Path | None = None) -> RelayConfig | None:
    path = path or config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return RelayConfig(**data) if isinstance(data, dict) else None
    except (OSError, UnicodeError, ValueError, TypeError):
        return None


def save_config(config: RelayConfig, path: Path | None = None) -> None:
    path = path or config_path()
    atomic_write_json(path, asdict(config))
    if os.name != "nt":
        path.chmod(0o600)


def configured_port(previous: RelayConfig | None = None) -> int:
    """The port ``UG_COPILOT_APP_RELAY_PORT`` selects, else ``previous``'s, else the default."""
    value = os.environ.get(PORT_ENV, "").strip()
    if not value:
        return previous.port if previous else DEFAULT_PORT
    if not value.isdigit() or not 1024 <= int(value) <= 65535:
        raise RuntimeError(f"{PORT_ENV} must be a port from 1024 to 65535, not {value!r}.")
    return int(value)


def _probe_answer(probe_key: str, nonce: str) -> str:
    return hmac.new(probe_key.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def probe(config: RelayConfig, *, timeout: float = 2.0) -> ProbeResult:
    """Whether ``config``'s port is served by this user's relay, by something else, or nothing."""
    nonce = secrets.token_hex(16)
    url = f"{config.inference_url}{PROBE_PATH}"
    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = client.get(url, params={"nonce": nonce})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        # Windows retries a refused connection until the connect timeout.
        return "down"
    except httpx.HTTPError:
        return "other"
    try:
        answer = response.json().get("answer")
    except (ValueError, AttributeError):
        return "other"
    expected = _probe_answer(config.probe_key, nonce)
    if response.status_code != 200 or not isinstance(answer, str):
        return "other"
    if not hmac.compare_digest(answer, expected):
        return "other"
    return "ours" if response.json().get("version") == _ug_version() else "stale"


def _ug_version() -> str:
    from ucode.telemetry import ug_version

    return ug_version()


def read_status(path: Path | None = None) -> dict[str, Any]:
    path = path or status_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _write_status(path: Path, **fields: object) -> None:
    try:
        atomic_write_json(path, {**read_status(path), **fields})
    except (OSError, RuntimeError):
        pass


class _AppRelayHandler(copilot_relay._CopilotRelayHandler):
    # Set by the server factory.
    probe_key: str
    status_path: Path
    caller_allowed: Callable[[int, int], bool]
    _caller_ok: bool | None = None

    def _handle(self) -> None:
        if self._caller_ok is None:
            port = cast("tuple[str, int]", self.server.server_address)[1]
            self._caller_ok = self.caller_allowed(self.client_address[1], port)
        if not self._caller_ok:
            self._reject(400, _OTHER_USER_MESSAGE)
            return
        call = self._local_call()
        if call == PROBE_PATH and self.command == "GET":
            nonce = parse_qs(self.path.partition("?")[2]).get("nonce", [""])[0]
            self._send_json(
                200,
                {
                    "answer": _probe_answer(self.probe_key, nonce),
                    "version": _ug_version(),
                },
            )
            return
        if (self.command, call) == _MODELS_CALL:
            # The runtime lists GitHub's own models; the relay adds none.
            self._send_json(200, {"object": "list", "data": []})
            return
        super()._handle()

    def _local_call(self) -> str | None:
        raw_path = self.path.partition("?")[0]
        port = cast("tuple[str, int]", self.server.server_address)[1]
        if (
            not copilot_relay._is_normalized(raw_path)
            or self.headers.get_all("Host") != [f"{LOOPBACK_HOST}:{port}"]
            or self.headers.get("Origin") is not None
        ):
            return None
        return self._relay_path(raw_path)

    def _send_json(self, status: int, payload: object) -> None:
        self._drain()
        body = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def _forward(self) -> None:
        if self._gateway_call and not self.cache.token:
            try:
                self.cache.refresh()
            except RuntimeError as exc:
                self._drain()
                if self._on_refresh_failure(exc):
                    return
        super()._forward()

    def _relay_response(self, resp: httpx.Response, **kwargs: Any) -> None:
        if self._gateway_call:
            path = self.path.split("?", 1)[0]
            _write_status(
                self.status_path,
                last_turn={"time": _now(), "path": path, "status": resp.status_code},
            )
        return super()._relay_response(resp, **kwargs)

    def _on_refresh_failure(self, exc: RuntimeError) -> bool:
        _write_status(
            self.status_path, last_turn={"time": _now(), "path": None, "status": "sign_in_failed"}
        )
        return super()._on_refresh_failure(exc)


def start(
    config: RelayConfig,
    token_provider: Callable[[bool], str],
    *,
    headers: dict[str, str],
    request_headers_adder: Callable[[Any, bytes | None], dict[str, str]] | None,
    caller_allowed: Callable[[int, int], bool],
    status_file: Path | None = None,
    copilot_host: Callable[[str], str | None] | None = None,
) -> Any:
    """Start the relay on ``config.port``; raises OSError when the port is taken."""
    handler = type(
        "BoundAppRelayHandler",
        (_AppRelayHandler,),
        {
            "probe_key": config.probe_key,
            "status_path": status_file or status_path(),
            "caller_allowed": staticmethod(caller_allowed),
        },
    )
    server, cache, client = copilot_relay.start_copilot_relay_proxy(
        config.workspace,
        token_provider,
        session_secret=config.secret,
        provider_service=config.provider_service,
        sign_in_hint=(
            f"Run `databricks auth login --host {config.workspace}` or `ug configure --agents "
            "copilot`, then try again."
        ),
        added_headers=headers,
        request_headers_adder=request_headers_adder,
        copilot_host=copilot_host,
        port=config.port,
        handler_type=handler,
    )
    _write_status(status_file or status_path(), pid=os.getpid(), port=config.port, started=_now())
    return server, cache, client


def wait_until_up(config: RelayConfig, *, timeout: float = 8.0) -> ProbeResult:
    """Probe until the relay answers or ``timeout`` passes; the last probe's result."""
    deadline = time.monotonic() + timeout
    while True:
        result = probe(config)
        if result != "down" or time.monotonic() >= deadline:
            return result
        time.sleep(0.25)


def _first_token_may_fail(provider: Callable[[bool], str]) -> Callable[[bool], str]:
    # The relay starts at login, maybe before the Databricks login is usable; the first turn then
    # gets the sign-in hint instead of a relay that isn't there.
    started = False

    def tokens(force: bool) -> str:
        nonlocal started
        if started:
            return provider(force)
        started = True
        try:
            return provider(force)
        except RuntimeError:
            return ""

    return tokens


def serve(workspace_id: str | None = None) -> None:
    """Run the relay from :func:`config_path` until the service manager stops it."""
    from ucode.agents.copilot import (
        _token_provider,
        managed_http_headers,
        proxy_headers,
        seat_runtime_headers,
    )
    from ucode.databricks import apply_pat_environment
    from ucode.managed_config import load_managed_state
    from ucode.managed_resolve import resolve_state
    from ucode.os_compatibility.loopback_peer_cross_os import same_user
    from ucode.workspace import pin, state_workspace_key

    config = load_config()
    if config is None:
        raise RuntimeError(
            "ug's GitHub Copilot app relay isn't configured. Run `ug configure --agents copilot`."
        )
    os.environ.update(config.env)
    state: dict[str, Any] = {
        "workspace": config.workspace,
        "profile": config.profile,
        **config.state,
    }
    if workspace_id:
        pin(config.workspace, workspace_id)
    if managed := load_managed_state(state_workspace_key(state)):
        state = resolve_state(managed, state, "copilot")
    apply_pat_environment(state)
    server, _cache, _client = start(
        config,
        _first_token_may_fail(_token_provider(state)),
        headers=proxy_headers(state, user_agent=False),
        request_headers_adder=seat_runtime_headers(managed_http_headers(state)),
        caller_allowed=same_user,
    )
    # The service manager stops this with SIGTERM, which exits without cleanup, and nothing needs it.
    server.serve_forever()
