"""Hardened Unix domain socket server for the Unity Gateway privileged writer.

Security invariants:
- Scrubs ambient ``DATABRICKS_*``, ``PYTHON*``, ``CODEX_*``, ``LD_*``,
  ``DYLD_*``, proxy, TLS override, and ``HOME`` environment variables at startup,
  locks ``PATH`` to root-owned system directories, and initializes the process
  TLS trust store via ``ucode.tls.apply()``.
- Enforces kernel peer credentials (``LOCAL_PEERCRED`` / ``SO_PEERCRED``) on
  every connection, enforces total per-connection deadlines, caps total and
  per-UID concurrent connections via a non-blocking admission gate, and
  rate-limits refreshes per OS UID.
- Separates fast state access (``status``) from serialized refresh execution so
  slow network calls never stall status queries.
- Never runs ``npm``, never installs CLIs, never calls ``sudo``, never reads
  files in user home directories, and never logs or persists access tokens.
"""

from __future__ import annotations

import argparse
import functools
import json
import logging
import os
import secrets
import signal
import socket
import stat
import sys
import threading
import time
from collections.abc import Callable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from ucode import managed_config, managed_files, managed_resolve, published_agent_config, tls
from ucode.daemon.config import (
    DEFAULT_DAEMON_CONFIG_PATH,
    MACOS_SYSTEM_SYMLINK_ANCESTORS,
    DaemonConfig,
    DaemonConfigError,
    load_daemon_config,
    verify_secure_path,
)
from ucode.daemon.identity import IdentityVerificationError, ScimMeFetcher, verify_user_token
from ucode.daemon.peer_auth import PeerAuthError, PeerCredentials, get_peer_credentials
from ucode.daemon.protocol import (
    DEFAULT_SOCKET_TIMEOUT_SECONDS,
    DaemonProtocolError,
    DaemonRequest,
    DaemonResponse,
    parse_request_bytes,
    read_bounded_line,
)
from ucode.daemon.writer_fs import (
    AllowlistedWriterFS,
    InstallIncompleteError,
    WriterFilesystemError,
    default_inplace_allowlist,
)
from ucode.workspace import split_workspace_key
from ucode.workspace_key import workspace_key

logger = logging.getLogger(__name__)

_SAFE_SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

_SCRUB_EXACT_ENV = frozenset(
    {
        "VIRTUAL_ENV",
        "UG_SKIP_OS_SETTINGS",
        "UG_WORKSPACE",
        "UCODE_DEBUG",
        "HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
    }
)
_SCRUB_PREFIX_ENV = ("DATABRICKS_", "PYTHON", "CODEX_", "LD_", "DYLD_", "SSL_CERT_")

DEFAULT_MIN_REFRESH_GAP_SECONDS = 5.0
MAX_CONCURRENT_CONNECTIONS = 8
MAX_ACTIVE_CONNECTIONS_PER_UID = 2


def scrub_runtime_environment(env: MutableMapping[str, str] | None = None) -> None:
    """Remove untrusted environment variables and pin ``PATH`` to root-owned system dirs."""
    target = os.environ if env is None else env
    for key in list(target.keys()):
        if key in _SCRUB_EXACT_ENV or key.startswith(_SCRUB_PREFIX_ENV):
            target.pop(key, None)
    target["PATH"] = _SAFE_SYSTEM_PATH


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class _WriterState:
    """Non-secret runtime state persisted inside the writer's own protected directory."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.bound_user: str | None = None
        self.last_user: str | None = None
        self.last_peer_uid: int | None = None
        self.last_update_time: str | None = None
        self.last_refresh_at: str | None = None
        self.last_error: str | None = None
        self._load()

    def _load(self) -> None:
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.path, flags)
        except OSError:
            return
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                return
            raw = os.read(fd, 65536)
        finally:
            os.close(fd)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for attr in (
            "bound_user",
            "last_user",
            "last_update_time",
            "last_refresh_at",
            "last_error",
        ):
            val = data.get(attr)
            if isinstance(val, str) and val:
                setattr(self, attr, val)
        uid_val = data.get("last_peer_uid")
        if isinstance(uid_val, int) and not isinstance(uid_val, bool) and uid_val >= 0:
            self.last_peer_uid = uid_val

    def save(self, *, strict: bool = False) -> None:
        payload = {
            "bound_user": self.bound_user,
            "last_user": self.last_user,
            "last_peer_uid": self.last_peer_uid,
            "last_update_time": self.last_update_time,
            "last_refresh_at": self.last_refresh_at,
            "last_error": self.last_error,
        }
        encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        tmp_path = self.path.parent / f".{self.path.name}.tmp.{secrets.token_hex(8)}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd: int | None = None
        try:
            fd = os.open(tmp_path, flags, 0o640)
            view = memoryview(encoded)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            os.fsync(fd)
            os.close(fd)
            fd = None
            os.replace(tmp_path, self.path)
        except OSError as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            logger.warning(
                "Failed to persist writer state at %s: %s", self.path, type(exc).__name__
            )
            if strict:
                raise WriterFilesystemError(
                    f"Could not persist daemon state at {self.path}: {type(exc).__name__}"
                ) from exc


ConfigFetcher = Callable[[str, str], dict | None]
PlanBuilder = Callable[[str, dict, list[str], str], dict[Path, str | None]]


def build_managed_file_updates(
    workspace: str,
    raw_config: dict,
    agents: list[str],
    access_token: str,
) -> dict[Path, str | None]:
    """Compute the full set of machine-wide managed files for a narrow refresh.

    Skips CLI installs, ``npm install -g``, and interactive prompts while reusing
    ``published_agent_config.plan_agents`` and the managed settings + marker files.
    """
    from ucode import mcp

    key = workspace_key(workspace, None)
    host = split_workspace_key(key)[0]
    manifest = managed_config.normalize_managed_config(raw_config)
    previous = managed_files.published_agent_config_marker()
    enabled = manifest.get("enabled_agents") or {}

    published_agent_config._reject_relayed_services(
        manifest, [a for a in agents if a in enabled], host, access_token
    )
    mcp_entries: dict[str, dict[str, dict]] = {"claude": {}, "codex": {}}
    claude_mcp_names: set[str] = set()
    if any(agent in enabled for agent in agents):
        mcp_entries, claude_mcp_names = mcp.resolve_machine_mcp_entries(
            manifest, host, profile=None, token=access_token
        )

    get_token = functools.cache(lambda: access_token)
    for agent in agents:
        if agent in enabled:
            manifest, _ = managed_resolve.expand_managed_model_sources(
                manifest, agent, host, get_token, strict=True
            )

    plans = published_agent_config.plan_agents(
        manifest,
        host,
        agents,
        mcp_entries,
        previous,
        claude_mcp_names=claude_mcp_names,
        get_token=lambda: access_token,
    )

    updates: dict[Path, str | None] = {}
    for plan in plans:
        for path, text in plan.files.items():
            updates[path] = text

    marker_path = managed_files.PUBLISHED_AGENT_CONFIG_MARKER_PATH
    marker_text = (
        json.dumps(
            published_agent_config._next_state(key, plans, previous),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    updates[marker_path] = marker_text

    # Persist the workspace managed-settings policy file in the same transaction.
    policy_path = managed_files.UNITY_GATEWAY_MANAGED_SETTINGS_PATH
    policy_doc: dict[str, object] = {
        "workspace": key,
        "config": raw_config,
    }
    updates[policy_path] = json.dumps(policy_doc, indent=2, sort_keys=True) + "\n"
    return updates


class WriterService:
    """Core request handler for the privileged writer daemon (transport-agnostic)."""

    def __init__(
        self,
        config: DaemonConfig,
        *,
        writer_fs: AllowlistedWriterFS | None = None,
        scim_fetcher: ScimMeFetcher | None = None,
        config_fetcher: ConfigFetcher | None = None,
        plan_builder: PlanBuilder | None = None,
        min_refresh_gap_seconds: float = DEFAULT_MIN_REFRESH_GAP_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        if writer_fs is None:
            inplace = set(default_inplace_allowlist())
            if config.desktop_plist_path is not None:
                inplace.add(config.desktop_plist_path)
            self.writer_fs = AllowlistedWriterFS(allowed_inplace_paths=frozenset(inplace))
        else:
            self.writer_fs = writer_fs
        self._scim_fetcher = scim_fetcher
        self._config_fetcher = (
            published_agent_config.fetch_published if config_fetcher is None else config_fetcher
        )
        self._plan_builder = build_managed_file_updates if plan_builder is None else plan_builder
        self._min_refresh_gap_seconds = min_refresh_gap_seconds
        self._clock = clock
        # Fast lock for state reads/writes and rate-limit bookkeeping; never held over network I/O.
        self._state_lock = threading.Lock()
        # Serializes refresh network fetch + managed-file apply operations.
        self._refresh_lock = threading.Lock()
        self._last_refresh_by_uid: dict[int, float] = {}
        self._last_signout_by_uid: dict[int, float] = {}
        self._state = _WriterState(config.state_path)

    def _authorize_peer(self, peer: PeerCredentials) -> None:
        if (
            self.config.allowed_client_uids is not None
            and peer.uid not in self.config.allowed_client_uids
        ):
            raise PeerAuthError(f"Client uid={peer.uid} is not allowed to call this daemon.")

    def _can_see_user_details(self, peer: PeerCredentials) -> bool:
        return peer.uid == 0 or (
            self._state.last_peer_uid is not None and peer.uid == self._state.last_peer_uid
        )

    def handle_request(self, request: DaemonRequest, peer: PeerCredentials) -> DaemonResponse:
        """Process a validated IPC request from a kernel-authenticated peer."""
        try:
            self._authorize_peer(peer)
        except PeerAuthError as exc:
            logger.warning("Rejected IPC peer uid=%s: %s", peer.uid, exc)
            return DaemonResponse(ok=False, status="forbidden", error=str(exc))

        if request.command == "status":
            with self._state_lock:
                can_view = self._can_see_user_details(peer)
                return DaemonResponse(
                    ok=True,
                    status="ready" if self._state.last_user else "signed_out",
                    workspace=self.config.workspace,
                    user=self._state.last_user if can_view else None,
                    update_time=self._state.last_update_time,
                    last_refresh_at=self._state.last_refresh_at,
                    error=self._state.last_error if can_view else None,
                )

        if request.command == "sign_out":
            return self._handle_sign_out(peer)

        # request.command == "refresh"
        assert request.access_token is not None
        return self._handle_refresh(request.access_token, peer)

    def _handle_sign_out(self, peer: PeerCredentials) -> DaemonResponse:
        with self._state_lock:
            now = self._clock()
            prev = self._last_signout_by_uid.get(peer.uid)
            if prev is not None and (now - prev) < self._min_refresh_gap_seconds:
                return DaemonResponse(
                    ok=False,
                    status="rate_limited",
                    error="Sign-out rate limit exceeded; try again shortly.",
                    workspace=self.config.workspace,
                )
            if self._state.last_peer_uid is not None and peer.uid not in (
                0,
                self._state.last_peer_uid,
            ):
                logger.warning("Rejected sign_out from uid=%s", peer.uid)
                return DaemonResponse(
                    ok=False,
                    status="forbidden",
                    error="Only root or the active signed-in user may sign out.",
                    workspace=self.config.workspace,
                )
            self._last_signout_by_uid[peer.uid] = now
            self._state.last_user = None
            self._state.last_peer_uid = None
            self._state.last_update_time = None
            self._state.last_error = None
            self._state.save()
            logger.info("Cleared active daemon session for uid=%s", peer.uid)
            return DaemonResponse(
                ok=True,
                status="signed_out",
                workspace=self.config.workspace,
            )

    def _handle_refresh(self, access_token: str, peer: PeerCredentials) -> DaemonResponse:
        # Check per-UID rate limit quickly under _state_lock without blocking status calls.
        with self._state_lock:
            now = self._clock()
            prev = self._last_refresh_by_uid.get(peer.uid)
            if prev is not None and (now - prev) < self._min_refresh_gap_seconds:
                return DaemonResponse(
                    ok=False,
                    status="rate_limited",
                    error="Refresh rate limit exceeded; try again shortly.",
                    workspace=self.config.workspace,
                )
            self._last_refresh_by_uid[peer.uid] = now
            bound = self._state.bound_user if self.config.bind_first_user else None

        with self._refresh_lock:
            # Re-read bound_user under _refresh_lock in case another refresh just bound it.
            with self._state_lock:
                bound = self._state.bound_user if self.config.bind_first_user else None

            try:
                verified = verify_user_token(
                    self.config.workspace,
                    access_token,
                    expected_user=self.config.expected_user,
                    bound_user=bound,
                    scim_fetcher=self._scim_fetcher,
                )
            except IdentityVerificationError as exc:
                msg = str(exc)
                with self._state_lock:
                    self._state.last_error = msg
                    self._state.save()
                logger.warning("Refresh unauthorized for uid=%s: %s", peer.uid, msg)
                return DaemonResponse(
                    ok=False,
                    status="unauthorized",
                    error=msg,
                    workspace=self.config.workspace,
                )

            try:
                raw_config = self._config_fetcher(self.config.workspace, access_token)
            except Exception as exc:
                msg = f"Failed to fetch coding agent configuration: {type(exc).__name__}"
                with self._state_lock:
                    self._state.last_error = msg
                    self._state.save()
                logger.warning("Config fetch failed for uid=%s: %s", peer.uid, type(exc).__name__)
                return DaemonResponse(
                    ok=False,
                    status="fetch_error",
                    error=msg,
                    workspace=self.config.workspace,
                    user=verified.username,
                )

            if raw_config is None:
                msg = "No published coding agent configuration found for workspace."
                with self._state_lock:
                    self._state.last_error = msg
                    self._state.save()
                return DaemonResponse(
                    ok=False,
                    status="not_found",
                    error=msg,
                    workspace=self.config.workspace,
                    user=verified.username,
                )

            update_time = managed_config.managed_update_time(raw_config)
            with self._state_lock:
                unchanged_watermark = (
                    update_time is not None
                    and self._state.last_user == verified.username
                    and self._state.last_update_time == update_time
                )
            if unchanged_watermark:
                now_iso = _utc_now_iso()
                with self._state_lock:
                    self._state.last_peer_uid = peer.uid
                    self._state.last_refresh_at = now_iso
                    self._state.last_error = None
                    self._state.save()
                logger.info("Refresh unchanged for user=%s uid=%s", verified.username, peer.uid)
                return DaemonResponse(
                    ok=True,
                    status="unchanged",
                    workspace=self.config.workspace,
                    user=verified.username,
                    update_time=update_time,
                    changed=False,
                    last_refresh_at=now_iso,
                )

            # If bind_first_user is enabled and not yet bound, persist the binding BEFORE applying
            # files so a state-save failure cannot leave files applied with an unbound machine.
            if self.config.bind_first_user and bound is None:
                try:
                    with self._state_lock:
                        self._state.bound_user = verified.username
                        self._state.save(strict=True)
                except WriterFilesystemError as exc:
                    with self._state_lock:
                        self._state.bound_user = None
                        self._state.last_error = str(exc)
                    return DaemonResponse(
                        ok=False,
                        status="write_error",
                        error=str(exc),
                        workspace=self.config.workspace,
                        user=verified.username,
                    )

            try:
                updates = self._plan_builder(
                    self.config.workspace,
                    raw_config,
                    list(self.config.agents),
                    access_token,
                )
                changed = self.writer_fs.apply_transaction(updates)
            except InstallIncompleteError as exc:
                msg = str(exc)
                with self._state_lock:
                    self._state.last_error = msg
                    self._state.save()
                logger.error("Refresh failed (install incomplete): %s", msg)
                return DaemonResponse(
                    ok=False,
                    status="install_incomplete",
                    error=msg,
                    workspace=self.config.workspace,
                    user=verified.username,
                )
            except Exception as exc:
                # Never echo arbitrary exception strings that could carry caller tokens.
                msg = (
                    str(exc)
                    if isinstance(exc, WriterFilesystemError)
                    else f"Failed to apply managed configuration: {type(exc).__name__}"
                )
                with self._state_lock:
                    self._state.last_error = msg
                    self._state.save()
                logger.error("Refresh write failed for uid=%s: %s", peer.uid, type(exc).__name__)
                return DaemonResponse(
                    ok=False,
                    status="write_error",
                    error=msg,
                    workspace=self.config.workspace,
                    user=verified.username,
                )

            now_iso = _utc_now_iso()
            with self._state_lock:
                self._state.last_user = verified.username
                self._state.last_peer_uid = peer.uid
                self._state.last_update_time = update_time
                self._state.last_refresh_at = now_iso
                self._state.last_error = None
                self._state.save()
            logger.info(
                "Refresh %s for user=%s uid=%s update_time=%s",
                "applied" if changed else "unchanged",
                verified.username,
                peer.uid,
                update_time,
            )
            return DaemonResponse(
                ok=True,
                status="applied" if changed else "unchanged",
                workspace=self.config.workspace,
                user=verified.username,
                update_time=update_time,
                changed=changed,
                last_refresh_at=now_iso,
            )


class WriterUnixServer:
    """Hardened Unix domain socket listener wrapping :class:`WriterService`."""

    def __init__(
        self,
        service: WriterService,
        *,
        socket_dir_owner_uid: int | None = 0,
        stop_at: Path | None = None,
        socket_mode: int = 0o666,
        socket_timeout_seconds: float = DEFAULT_SOCKET_TIMEOUT_SECONDS,
        max_concurrent_connections: int = MAX_CONCURRENT_CONNECTIONS,
        max_active_per_uid: int = MAX_ACTIVE_CONNECTIONS_PER_UID,
    ) -> None:
        self.service = service
        self.socket_path = service.config.socket_path
        self._socket_dir_owner_uid = socket_dir_owner_uid
        self._stop_at = stop_at
        self._socket_mode = socket_mode
        self._socket_timeout_seconds = socket_timeout_seconds
        self._max_concurrent = max_concurrent_connections
        self._max_active_per_uid = max_active_per_uid
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._slots = threading.BoundedSemaphore(max_concurrent_connections)
        self._uid_lock = threading.Lock()
        self._active_by_uid: dict[int, int] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent_connections,
            thread_name_prefix="ugwriter-ipc",
        )

    def bind(self) -> None:
        allow_symlinks = MACOS_SYSTEM_SYMLINK_ANCESTORS if self._stop_at is None else frozenset()
        verify_secure_path(
            self.socket_path.parent,
            expected_owner_uid=self._socket_dir_owner_uid,
            expect_dir=True,
            allow_symlink_ancestors=allow_symlinks,
            stop_at=self._stop_at,
        )
        # Refuse symlink at existing socket path; remove stale socket only if it is a socket.
        try:
            st = os.lstat(self.socket_path)
        except FileNotFoundError:
            st = None
        if st is not None:
            if not stat.S_ISSOCK(st.st_mode):
                raise DaemonConfigError(f"Refusing to overwrite non-socket at {self.socket_path}")
            os.unlink(self.socket_path)

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # Bind under restrictive umask, then set explicit mode so there is no permissive window.
        old_umask = os.umask(0o177)
        try:
            sock.bind(str(self.socket_path))
            os.chmod(self.socket_path, self._socket_mode)
        except Exception:
            sock.close()
            raise
        finally:
            os.umask(old_umask)
        sock.listen(self._max_concurrent)
        sock.settimeout(0.5)
        self._sock = sock

    def _reject_immediately(self, conn: socket.socket, status: str, error: str) -> None:
        try:
            conn.settimeout(1.0)
            resp = DaemonResponse(ok=False, status=status, error=error)
            conn.sendall(resp.to_wire_bytes())
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve_connection(self, conn: socket.socket, peer: PeerCredentials) -> None:
        try:
            raw = read_bounded_line(conn, total_timeout_seconds=self._socket_timeout_seconds)
            request = parse_request_bytes(raw)
            response = self.service.handle_request(request, peer)
        except (DaemonProtocolError, PeerAuthError) as exc:
            response = DaemonResponse(ok=False, status="bad_request", error=str(exc))
        except TimeoutError:
            response = DaemonResponse(ok=False, status="timeout", error="IPC request timed out.")
        except Exception:
            logger.exception("Unhandled error while serving IPC connection for uid=%s", peer.uid)
            response = DaemonResponse(
                ok=False,
                status="internal_error",
                error="Internal daemon error.",
            )
        try:
            conn.settimeout(5.0)
            conn.sendall(response.to_wire_bytes())
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._uid_lock:
                remaining = self._active_by_uid.get(peer.uid, 1) - 1
                if remaining <= 0:
                    self._active_by_uid.pop(peer.uid, None)
                else:
                    self._active_by_uid[peer.uid] = remaining
            self._slots.release()

    def serve_forever(self) -> None:
        if self._sock is None:
            self.bind()
        assert self._sock is not None
        try:
            while not self._stop_event.is_set():
                try:
                    conn, _ = self._sock.accept()
                except TimeoutError:
                    continue
                except OSError as exc:
                    if self._stop_event.is_set():
                        break
                    # Survive transient accept errors (ECONNABORTED, EMFILE, ENFILE) without exiting.
                    logger.warning("Transient accept() error on daemon socket: %s", exc)
                    time.sleep(0.05)
                    continue

                if not self._slots.acquire(blocking=False):
                    self._reject_immediately(conn, "busy", "Daemon is busy; try again shortly.")
                    continue

                try:
                    peer = get_peer_credentials(conn)
                except PeerAuthError as exc:
                    self._slots.release()
                    self._reject_immediately(conn, "bad_request", str(exc))
                    continue

                with self._uid_lock:
                    active = self._active_by_uid.get(peer.uid, 0)
                    if active >= self._max_active_per_uid:
                        self._slots.release()
                        self._reject_immediately(
                            conn,
                            "busy",
                            "Too many concurrent connections from this user.",
                        )
                        continue
                    self._active_by_uid[peer.uid] = active + 1

                self._executor.submit(self._serve_connection, conn, peer)
        finally:
            self.close()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self._executor.shutdown(wait=True, cancel_futures=True)
        try:
            st = os.lstat(self.socket_path)
            if stat.S_ISSOCK(st.st_mode):
                os.unlink(self.socket_path)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    """Entrypoint for ``python -I -m ucode.daemon.server``."""
    scrub_runtime_environment()
    tls.apply()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(
        prog="ug-writer-daemon",
        description="Unity Gateway least-privilege MDM configuration writer daemon.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_DAEMON_CONFIG_PATH,
        help="Path to the root-owned daemon configuration JSON.",
    )
    args = parser.parse_args(argv)

    try:
        config = load_daemon_config(args.config)
    except DaemonConfigError as exc:
        print(f"ug-writer-daemon: invalid config: {exc}", file=sys.stderr)
        return 2

    service = WriterService(config)
    server = WriterUnixServer(service)

    def _handle_signal(_signum: int, _frame: object) -> None:
        server.stop()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        server.serve_forever()
    except DaemonConfigError as exc:
        print(f"ug-writer-daemon: startup failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
