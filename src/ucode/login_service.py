"""A per-user ug helper that the OS starts at login and restarts when it fails: a systemd user unit
on Linux, a LaunchAgent on macOS and a Task Scheduler logon task on Windows. The service file
carries a marker, so ug only ever replaces or removes one it wrote."""

from __future__ import annotations

import os
import plistlib
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from subprocess import CalledProcessError, list2cmdline
from xml.sax.saxutils import escape

from ucode import config_io
from ucode.config_io import write_text_file
from ucode.custom_oauth import CUSTOM_OAUTH_CLI_ENV_VAR
from ucode.managed_files import OS, current_os
from ucode.os_compatibility import subprocess_cross_os

MARKER = "# Managed by unity-gateway; do not edit."


# Settings a service started by the OS doesn't inherit from the configuring shell.
SERVICE_ENV = (
    "DATABRICKS_CONFIG_FILE",
    "DATABRICKS_AUTH_STORAGE",
    CUSTOM_OAUTH_CLI_ENV_VAR,
    *(
        name
        for proxy in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY")
        for name in (proxy, proxy.lower())
    ),
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "UG_TLS_TRUST_STORE",
)


@dataclass(frozen=True)
class LoginService:
    # The LaunchAgent label and Task Scheduler task name.
    label: str
    # The systemd user unit, e.g. ``ug-example.service``.
    unit: str


def service_path(service: LoginService) -> Path:
    if current_os() is OS.MACOS:
        return Path.home() / "Library" / "LaunchAgents" / f"{service.label}.plist"
    if current_os() is OS.WINDOWS:
        # Task Scheduler keeps its own copy; this one records ownership and changes.
        return config_io.APP_DIR / f"{service.label}.xml"
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config_home.expanduser() / "systemd" / "user" / service.unit


def ug_argv(subcommand: list[str]) -> list[str]:
    """How the service starts ``ug <subcommand>``."""
    if current_os() is OS.WINDOWS:
        # pythonw runs it without a console window that closing would kill.
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return [
            str(pythonw if pythonw.is_file() else sys.executable),
            "-m",
            "ucode.cli",
            *subcommand,
        ]
    from ucode.databricks import ug_binary

    ug_path = ug_binary()
    if not os.path.isabs(ug_path):
        raise RuntimeError("Could not resolve an absolute ug executable for ug's login service.")
    return [ug_path, *subcommand]


def service_env() -> dict[str, str]:
    """The configuring shell's settings that the service needs after login."""
    env = {}
    for name in ("PATH", *SERVICE_ENV):
        value = os.environ.get(name)
        if name == "DATABRICKS_CONFIG_FILE" and value:
            value = str(Path(value).expanduser().absolute())
        if value:
            env[name] = value
    return env


def _run(argv: list[str], *, check: bool = True) -> bool:
    try:
        subprocess_cross_os.run(argv, check=True, capture_output=True, text=True)
    except CalledProcessError as exc:
        if not check:
            return False
        raise RuntimeError(f"{' '.join(argv)} failed: {exc.stderr}") from exc
    except OSError as exc:
        raise RuntimeError(f"{' '.join(argv)} failed: {exc}") from exc
    return True


def _read(path: Path) -> str:
    # UTF-16 is the encoding Task Scheduler exports and the only one schtasks documents reading.
    return path.read_text(encoding="utf-16" if current_os() is OS.WINDOWS else "utf-8")


def _write_private(path: Path, text: str) -> None:
    write_text_file(path, text)
    # A proxy setting in the environment may carry credentials.
    path.chmod(0o600)


def installed(service: LoginService) -> bool:
    path = service_path(service)
    try:
        return path.is_file() and not path.is_symlink() and MARKER in _read(path)
    except (OSError, UnicodeError):
        return False


def _systemd_quote(value: str, *, exec_start: bool = False) -> str:
    if any(char in value for char in "\r\n"):
        raise ValueError("systemd unit values cannot contain newlines")
    escaped = value.replace("%", "%%")
    if exec_start:
        escaped = escaped.replace("$", "$$")
    escaped = escaped.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _unit_text(argv: list[str], env: dict[str, str]) -> str:
    lines = [
        MARKER,
        "[Unit]",
        # Keep restarting however often it fails; the app's built-in turns need it.
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        # systemd expands `$` in ExecStart arguments but never in the executable path.
        "ExecStart="
        + " ".join(
            [_systemd_quote(argv[0]), *(_systemd_quote(a, exec_start=True) for a in argv[1:])]
        ),
        "Restart=always",
        "RestartSec=2s",
    ]
    lines.extend(f"Environment={_systemd_quote(f'{name}={value}')}" for name, value in env.items())
    lines.extend(["", "[Install]", "WantedBy=default.target", ""])
    return "\n".join(lines)


def _plist_text(service: LoginService, argv: list[str], env: dict[str, str]) -> str:
    plist = plistlib.dumps(
        {
            "Label": service.label,
            "ProgramArguments": argv,
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            "KeepAlive": True,
        }
    ).decode("utf-8")
    return plist.replace("<plist", f"<!-- {MARKER} -->\n<plist", 1)


def _task_text(argv: list[str]) -> str:
    # A non-admin may only register a logon trigger for their own account.
    user = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{MARKER}</Description></RegistrationInfo>
  <Triggers><LogonTrigger><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(argv[0])}</Command>
      <Arguments>{escape(list2cmdline(argv[1:]))}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def _wait_unloaded(target: str, timeout: float = 5.0) -> None:
    # bootout returns before launchd has torn the agent down, and a bootstrap before then fails.
    deadline = time.monotonic() + timeout
    while _run(["launchctl", "print", target], check=False) and time.monotonic() < deadline:
        time.sleep(0.1)


def ensure(service: LoginService, argv: list[str], *, restart: bool = False) -> None:
    """Install ``service`` to run ``argv`` at login and make sure it runs now. A changed definition
    or ``restart`` restarts a running one; otherwise a running one is left alone."""
    path = service_path(service)
    if path.is_symlink():
        raise RuntimeError(f"Refusing to replace a symlinked service file: {path}")
    if path.exists() and not installed(service):
        raise RuntimeError(f"Refusing to replace an unmanaged service file: {path}")
    env = service_env()
    if current_os() is OS.MACOS:
        text = _plist_text(service, argv, env)
        changed = not path.is_file() or _read(path) != text
        if changed:
            _write_private(path, text)
        target = f"gui/{os.getuid()}/{service.label}"
        loaded = _run(["launchctl", "print", target], check=False)
        if loaded and (changed or restart):
            # A loaded agent keeps its old definition; only a reload reads the new plist.
            _run(["launchctl", "bootout", target])
            _wait_unloaded(target)
            loaded = False
        if not loaded:
            _run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)])
        return
    if current_os() is OS.WINDOWS:
        text = _task_text(argv)
        changed = not path.is_file() or _read(path) != text
        if changed:
            write_text_file(path, text, encoding="utf-16")
        task = ["/TN", service.label]
        if changed or not _run(["schtasks", "/Query", *task], check=False):
            # /Create /F leaves a running task on its old command line, so end it first.
            _run(["schtasks", "/End", *task], check=False)
            _run(["schtasks", "/Create", *task, "/XML", str(path), "/F"])
        elif restart:
            _run(["schtasks", "/End", *task], check=False)
        # IgnoreNew keeps this from starting a second one next to a running one.
        _run(["schtasks", "/Run", *task])
        return
    text = _unit_text(argv, env)
    if path.is_file() and _read(path) == text:
        _run(["systemctl", "--user", "enable", service.unit])
        _run(["systemctl", "--user", "restart" if restart else "start", service.unit])
        return
    _write_private(path, text)
    _run(["systemctl", "--user", "daemon-reload"])
    _run(["systemctl", "--user", "enable", service.unit])
    _run(["systemctl", "--user", "restart", service.unit])


def remove(service: LoginService) -> bool:
    """Stop and remove ``service`` if ug installed it; returns whether it did."""
    path = service_path(service)
    if path.is_symlink():
        raise RuntimeError(f"Refusing to remove a symlinked service file: {path}")
    if not installed(service):
        return False
    if current_os() is OS.MACOS:
        _run(["launchctl", "bootout", f"gui/{os.getuid()}/{service.label}"], check=False)
        path.unlink(missing_ok=True)
        return True
    if current_os() is OS.WINDOWS:
        task = ["/TN", service.label]
        _run(["schtasks", "/End", *task], check=False)
        _run(["schtasks", "/Delete", *task, "/F"], check=False)
        path.unlink(missing_ok=True)
        return True
    _run(["systemctl", "--user", "disable", "--now", service.unit], check=False)
    path.unlink(missing_ok=True)
    _run(["systemctl", "--user", "daemon-reload"], check=False)
    return True
