"""Privileged MDM daemon and per-user sign-in agent for Unity Gateway.

Security boundary:
- The privileged writer service runs as a dedicated least-privilege account
  (``_ugwriter`` on macOS, ``LocalService`` on Windows) with narrow write access
  only to allowlisted machine-wide policy files.
- Callers on the local IPC channel may only trigger ``refresh(access_token)``,
  ``status()``, or ``sign_out()``. They can never supply file paths, config
  payloads, or workspace URLs.
- The writer never reads files inside user home directories and never invokes
  ``sudo``, ``npm``, or package installers during refresh.
"""

from ucode.daemon.config import DaemonConfig, DaemonConfigError, load_daemon_config
from ucode.daemon.protocol import (
    MAX_MESSAGE_BYTES,
    MAX_TOKEN_BYTES,
    PROTOCOL_VERSION,
    DaemonProtocolError,
    DaemonRequest,
    DaemonResponse,
)

__all__ = [
    "DaemonConfig",
    "DaemonConfigError",
    "DaemonProtocolError",
    "DaemonRequest",
    "DaemonResponse",
    "MAX_MESSAGE_BYTES",
    "MAX_TOKEN_BYTES",
    "PROTOCOL_VERSION",
    "load_daemon_config",
]
