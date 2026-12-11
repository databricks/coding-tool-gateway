"""Routes the GitHub Copilot app's own GitHub Copilot models through the seat relay on Copilot
runtimes that refuse the plugin's redirect (1.0.119 and later).

ug runs its relay (:mod:`ucode.copilot_app_relay`) as a login service and points GitHub Copilot's
managed ``copilotInferenceUrl`` at it. The setting is device-wide: every Copilot client on the
machine that reads managed settings (the app, Copilot CLI, VS Code's agent host) sends its built-in
inference there, for every local user, and the relay serves only the user who configured it.

ug only writes the setting once its relay answers, never replaces a ``copilotInferenceUrl`` it
didn't write, and stops the relay only after the setting is gone: with the setting and no relay,
the app's built-in turns fail rather than go to GitHub.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ucode import copilot_app_relay, login_service
from ucode.config_io import is_dry_run
from ucode.constants import LOOPBACK_HOST
from ucode.managed_files import (
    ManagedFileWriteUnavailable,
    copilot_managed_settings_path,
    machine_wide_only,
    managed_settings_skipped,
    read_managed_file,
    reconcile_managed_file,
    revert_managed_file,
)
from ucode.ui import print_note

DISPLAY = "GitHub Copilot"
# The managed-backup manifest's name for this file.
TOOL = "copilot"
URL_KEY = "copilotInferenceUrl"
AUTH_PROVIDER_KEY = "copilotInferenceAuthProvider"
_SERVICE_DESCRIPTION = "ug's GitHub Copilot app relay"


@dataclass(frozen=True)
class InferenceStatus:
    """The relay's part of the app's ``ug status`` row."""

    active: bool
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def _parse(text: str) -> dict:
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise RuntimeError(f"it isn't valid JSON ({exc})") from None
    if not isinstance(doc, dict):
        raise RuntimeError("it isn't a JSON object")
    return doc


def _dump(doc: dict) -> str:
    return json.dumps(doc, indent=2) + "\n"


def _managed() -> tuple[Path, dict] | None:
    """The managed settings file and its contents, or None on a platform without one. Raises
    RuntimeError when the file can't be read as a JSON object."""
    path = copilot_managed_settings_path()
    if path is None:
        return None
    text = read_managed_file(path)
    if text is None:
        return path, {}
    try:
        return path, _parse(text)
    except RuntimeError as exc:
        raise RuntimeError(
            f"GitHub Copilot's managed settings at {path} can't be read: {exc}"
        ) from None


def managed_url() -> str | None:
    try:
        managed = _managed()
    except RuntimeError:
        return None
    value = managed[1].get(URL_KEY) if managed else None
    return value if isinstance(value, str) else None


def _ours(url: object, config: copilot_app_relay.RelayConfig | None) -> bool:
    """Whether ``url`` is one ug wrote for ``config``'s relay, on any port."""
    if config is None or not isinstance(url, str):
        return False
    prefix = f"http://{LOOPBACK_HOST}:"
    port, _, secret = url.removeprefix(prefix).partition("/")
    return url.startswith(prefix) and port.isdigit() and secret == config.secret


def relay_argv(workspace: str) -> list[str]:
    """The ``ug`` arguments the login service runs the relay with."""
    from ucode.workspace import workspace_id_args

    return ["copilot-app-relay", *workspace_id_args(workspace)]


def configure(state: dict, provider: str) -> str | None:
    """Run the relay for ``provider`` and point the managed ``copilotInferenceUrl`` at it.

    Returns None once both are in place, else why not (problems only warn)."""
    if is_dry_run():
        print_note("Dry run: GitHub Copilot's managed copilotInferenceUrl isn't changed.")
        return "dry run"
    if machine_wide_only():
        return (
            "the relay runs as one user, so `ug configure --global` doesn't set it up. Run `ug "
            "configure --agents copilot` as the user who uses the app"
        )
    if managed_settings_skipped():
        return (
            "it needs GitHub Copilot's machine-wide managed settings, which this run doesn't "
            "write (`--user`, UG_SKIP_OS_SETTINGS or a published configuration)"
        )
    previous = copilot_app_relay.load_config()
    try:
        managed = _managed()
        port = copilot_app_relay.configured_port(previous)
    except RuntimeError as exc:
        return str(exc)
    if managed is None:
        return "this platform has no GitHub Copilot managed settings"
    path, doc = managed
    current = doc.get(URL_KEY)
    if current is not None and not _ours(current, previous):
        return f"{path} already sets {URL_KEY} to another gateway, and ug leaves it"
    if AUTH_PROVIDER_KEY in doc:
        return (
            f"{path} sets {AUTH_PROVIDER_KEY}, which would replace the GitHub token the relay "
            "needs, and ug leaves it"
        )
    env = {name: value for name, value in login_service.service_env().items() if name != "PATH"}
    config = copilot_app_relay.new_config(
        state["workspace"], state.get("profile"), provider, port, previous, env, state
    )
    holder = copilot_app_relay.probe(config)
    if holder == "other":
        return (
            f"another program already listens on 127.0.0.1:{port}. Set {copilot_app_relay.PORT_ENV} "
            "to a free port, then run `ug configure --agents copilot` again"
        )
    try:
        copilot_app_relay.save_config(config)
        login_service.ensure(
            copilot_app_relay.SERVICE,
            login_service.ug_argv(relay_argv(config.workspace)),
            restart=config != previous or holder != "ours",
        )
    except (OSError, RuntimeError, ValueError) as exc:
        return f"ug couldn't start {_SERVICE_DESCRIPTION}: {exc}"
    if (up := copilot_app_relay.wait_until_up(config)) != "ours":
        _restore(previous, config, current)
        return (
            f"{_SERVICE_DESCRIPTION} didn't answer on 127.0.0.1:{port}"
            + (" (another program holds the port)" if up == "other" else "")
            + ", so ug didn't set copilotInferenceUrl"
        )
    if current == config.inference_url:
        return None
    try:
        reconcile_managed_file(
            path,
            _dump({**doc, URL_KEY: config.inference_url}),
            tool=TOOL,
            display=DISPLAY,
            owned_paths=[[URL_KEY]],
            parser=_parse,
            quiet=True,
        )
    except (ManagedFileWriteUnavailable, RuntimeError) as exc:
        _restore(previous, config, current)
        print_note(
            f'To finish, an administrator sets "{URL_KEY}": "{config.inference_url}" in {path} '
            "(or delivers it through device management)."
        )
        return f"ug couldn't update {path}: {exc}"
    return None


def _restore(
    previous: copilot_app_relay.RelayConfig | None,
    config: copilot_app_relay.RelayConfig,
    current: object,
) -> None:
    """Put the relay back on the port the managed URL still names, after a port move failed."""
    if previous is None or previous.port == config.port or current != previous.inference_url:
        return
    try:
        copilot_app_relay.save_config(previous)
        login_service.ensure(
            copilot_app_relay.SERVICE,
            login_service.ug_argv(relay_argv(previous.workspace)),
            restart=True,
        )
    except (OSError, RuntimeError, ValueError):
        return
    copilot_app_relay.wait_until_up(previous)


def remove() -> str:
    """Take ug's ``copilotInferenceUrl`` out of the managed settings, then stop the relay.

    Returns a summary for revert."""
    if is_dry_run():
        return "dry run"
    config = copilot_app_relay.load_config()
    if config is None and not login_service.installed(copilot_app_relay.SERVICE):
        try:
            revert_managed_file(TOOL, display=DISPLAY, parser=_parse, dumper=_dump)
        except RuntimeError as exc:
            return f"failed: {exc}"
        return "not set up"
    try:
        revert_managed_file(TOOL, display=DISPLAY, parser=_parse, dumper=_dump)
    except RuntimeError as exc:
        return f"failed: {exc}; ug's relay keeps running until copilotInferenceUrl is removed"
    if _ours(managed_url(), config):
        path = copilot_managed_settings_path()
        return (
            f"failed: {path} still points {URL_KEY} at ug's relay, so ug keeps it running. "
            "Have an administrator remove the key, then run `ug revert` again"
        )
    try:
        login_service.remove(copilot_app_relay.SERVICE)
    except (OSError, RuntimeError) as exc:
        return f"failed: ug couldn't stop {_SERVICE_DESCRIPTION}: {exc}"
    copilot_app_relay.config_path().unlink(missing_ok=True)
    copilot_app_relay.status_path().unlink(missing_ok=True)
    return "removed"


def set_up_for(provider: str) -> bool:
    """Whether ug's relay is configured for ``provider``."""
    config = copilot_app_relay.load_config()
    return config is not None and config.provider_service == provider


def set_up() -> bool:
    """Whether ug has its relay configured for the app."""
    return copilot_app_relay.load_config() is not None or login_service.installed(
        copilot_app_relay.SERVICE
    )


def status(provider: str) -> InferenceStatus:
    config = copilot_app_relay.load_config()
    warnings: list[str] = []
    notes: list[str] = []
    rerun = "Run `ug configure --agents copilot` again."
    if config is None or config.provider_service != provider:
        return InferenceStatus(
            False, (f"ug's relay for the GitHub Copilot app isn't set up. {rerun}",)
        )
    url = managed_url()
    holder = copilot_app_relay.probe(config)
    if url != config.inference_url:
        warnings.append(
            f"GitHub Copilot's managed {URL_KEY} doesn't point at ug's relay, so the app's GitHub "
            f"Copilot models go to GitHub directly. {rerun}"
        )
    if holder == "down":
        warnings.append(
            f"{_SERVICE_DESCRIPTION} isn't running"
            + (
                ", so the app's built-in GitHub Copilot turns fail"
                if url == config.inference_url
                else ""
            )
            + f". {rerun}"
        )
    elif holder == "stale":
        warnings.append(f"{_SERVICE_DESCRIPTION} runs an earlier ug. {rerun}")
    elif holder == "other":
        warnings.append(
            f"Another program holds 127.0.0.1:{config.port}, the port of {_SERVICE_DESCRIPTION}. "
            f"Stop it, or set {copilot_app_relay.PORT_ENV} to a free port. {rerun}"
        )
    last = copilot_app_relay.read_status().get("last_turn")
    if isinstance(last, dict) and isinstance(last.get("time"), str):
        notes.append(f"Last relayed turn: {last['time']} ({last.get('status')})")
    else:
        notes.append("Last relayed turn: none yet")
    return InferenceStatus(
        url == config.inference_url and holder in ("ours", "stale"),
        tuple(warnings),
        tuple(notes),
    )
