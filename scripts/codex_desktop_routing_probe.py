# ruff: noqa: TID251
"""Standalone, marker-scoped manual Desktop hook probe; not a production installer.

Uses only stdlib so its copied hook stays independent of this checkout and ug imports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

MAX_FILE_BYTES = 2_000_000
MAX_RECEIPTS = 64
SAFE_ID = re.compile(r"[A-Za-z0-9_.:/\[\]-]{1,256}\Z")
OWNER_NAME = "codex-desktop-routing-probe"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identifier(value):
    return value if isinstance(value, str) and SAFE_ID.fullmatch(value) else None


def read_bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular file, not a symlink")
    with path.open("rb") as source:
        data = source.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("File exceeds probe size limit")
    return data


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".probe-", dir=path.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2) + "\n").encode()


def current_hooks(home: Path) -> bytes | None:
    hooks = home / "hooks.json"
    return read_bytes(hooks) if hooks.exists() or hooks.is_symlink() else None


def load_manifest(owner: Path, home: Path | None = None) -> dict:
    manifest = json.loads(read_bytes(owner / "manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("Unsupported probe manifest")
    if home is not None and manifest.get("codex_home") != str(home):
        raise ValueError("Probe belongs to a different Codex home; refusing")
    return manifest


def without_routing_environment(environment: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in environment.items()
        if not key.startswith(("ENABLE_SMART_ROUT", "ENABLE_SUBAGENT_MODEL", "UCODE_SMART_ROUTER"))
        and key
        not in {"SMART_ROUTER_CONFIG_VERSION", "SMART_ROUTER_NAME", "UCODE_SESSION_ENV_FILE"}
    }


def ug_version(binary: Path) -> str:
    try:
        result = subprocess.run(
            [str(binary), "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Pinned ug executable could not report its version") from None
    version = result.stdout.decode("ascii", errors="replace").strip()
    if result.returncode or not re.fullmatch(r"[0-9][A-Za-z0-9.+_-]{0,127}", version):
        raise ValueError("Pinned executable did not report a UG version")
    return version


def install(args, home: Path, owner: Path) -> dict:
    workspace = urlsplit(args.workspace)
    if (
        workspace.scheme != "https"
        or not workspace.hostname
        or workspace.username
        or workspace.password
        or workspace.fragment
    ):
        raise ValueError("Workspace must be an HTTPS URL without embedded credentials or fragment")
    if workspace.query or workspace.path not in {"", "/"}:
        raise ValueError("Use an origin workspace URL and explicit --workspace-id when needed")
    if not args.profile.strip() or any(
        ord(character) < 32 or ord(character) == 127 for character in args.profile
    ):
        raise ValueError("Supply a nonempty explicit profile without control characters")
    if (
        not args.ug_binary.is_absolute()
        or not args.ug_binary.is_file()
        or not os.access(args.ug_binary, os.X_OK)
    ):
        raise ValueError("--ug-binary must name an existing absolute executable")
    if not all(
        identifier(model)
        for model in [*args.model, *([args.requested_model] if args.requested_model else [])]
    ):
        raise ValueError("Models must be explicit model identifiers")
    if not Path(sys.executable).is_absolute() or not home.is_dir():
        raise ValueError("Use an absolute Python interpreter and an existing Codex home")
    if owner.exists():
        raise ValueError("Probe directory already exists; original snapshots are never overwritten")
    version = ug_version(args.ug_binary)
    original = current_hooks(home)
    document = json.loads(original) if original is not None else {}
    if not isinstance(document, dict) or not isinstance(document.setdefault("hooks", {}), dict):
        raise ValueError("hooks.json must contain a hooks object")
    handlers = document["hooks"].setdefault("PreToolUse", [])
    if not isinstance(handlers, list):
        raise ValueError("PreToolUse must be a list")
    try:
        owner.mkdir(mode=0o700)
    except FileExistsError:
        raise ValueError(
            "Probe directory already exists; original snapshots are never overwritten"
        ) from None
    marker = "ug_probe_" + secrets.token_hex(3)
    input_file = owner / f"input-{marker}.txt"
    requested = (
        f" Request original child model {args.requested_model}." if args.requested_model else ""
    )
    prompt = (
        "Keep your own model unchanged. Delegate to a fresh native child."
        + requested
        + f" Include marker {marker} in its assignment. Ask it to read the local file "
        f"{input_file} with a tool and return only its contents. Do not read the file yourself. "
        "Wait for the child and reply with only the value it returned."
    )
    value = secrets.token_hex(3)
    while value in prompt:
        value = secrets.token_hex(3)
    atomic_write(input_file, (value + "\n").encode())
    atomic_write(owner / "hooks.original", original or b"")
    atomic_write(owner / "probe.py", Path(__file__).read_bytes())
    command = shlex.join(
        [
            sys.executable,
            str(owner / "probe.py"),
            "_hook",
            "--codex-home",
            str(home),
            "--probe-dir",
            str(owner),
        ]
    )
    handlers.append(
        {
            "matcher": "Agent|.*spawn_agent$",
            "hooks": [{"type": "command", "command": command, "timeout": 45}],
        }
    )
    installed = json_bytes(document)
    mode = stat.S_IMODE((home / "hooks.json").stat().st_mode) if original is not None else 0o600
    manifest = {
        "version": 1,
        "state": "prepared",
        "codex_home": str(home),
        "marker": marker,
        "ug_binary": str(args.ug_binary),
        "ug_version": version,
        "workspace": args.workspace,
        "profile": args.profile,
        "models": list(dict.fromkeys(args.model)),
        "workspace_id": args.workspace_id,
        "original_exists": original is not None,
        "original_sha256": digest(original or b""),
        "original_mode": mode,
        "installed_sha256": digest(installed),
    }
    atomic_write(owner / "manifest.json", json_bytes(manifest))
    if current_hooks(home) != original:
        raise ValueError(
            "hooks.json changed during preparation; snapshot retained, hooks untouched"
        )
    atomic_write(home / "hooks.json", installed, mode)
    manifest["state"] = "installed"
    atomic_write(owner / "manifest.json", json_bytes(manifest))
    return {"probe_dir": str(owner), "prompt": prompt, "inference_verified": False}


def restore(home: Path, owner: Path) -> dict:
    manifest = load_manifest(owner, home)
    if manifest["state"] == "restored":
        raise ValueError("Probe already restored; snapshot retained")
    current = current_hooks(home)
    if (
        current is None
        or digest(current) != manifest["installed_sha256"]
        or stat.S_IMODE((home / "hooks.json").stat().st_mode) != manifest["original_mode"]
    ):
        raise ValueError(
            "hooks.json changed after installation; refusing restore, snapshot retained"
        )
    original = read_bytes(owner / "hooks.original")
    if digest(original) != manifest["original_sha256"]:
        raise ValueError("Original snapshot changed; refusing restore")
    if manifest["original_exists"]:
        atomic_write(home / "hooks.json", original, manifest["original_mode"])
    else:
        (home / "hooks.json").unlink()
    manifest["state"] = "restored"
    atomic_write(owner / "manifest.json", json_bytes(manifest))
    return {"state": "restored", "snapshot_retained": True}


def transcript_metadata(payload: dict, home: Path) -> dict:
    reference = payload.get("transcript_path")
    if not isinstance(reference, str):
        return {}
    transcript = Path(reference).resolve()
    if not transcript.is_relative_to((home / "sessions").resolve()):
        return {}
    try:
        with transcript.open("rb") as source:
            for _ in range(8):
                record = json.loads(source.readline(16_384))
                if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
                    continue
                metadata = record.get("payload", {})
                if record.get("type") == "session_meta" and metadata.get("id") == payload.get(
                    "session_id"
                ):
                    originator = metadata.get("originator")
                    return {
                        "originator": originator
                        if isinstance(originator, str)
                        and re.fullmatch(r"[A-Za-z0-9 ._-]{1,64}", originator)
                        else None,
                        "model_provider": identifier(metadata.get("model_provider")),
                    }
    except (OSError, ValueError):
        return {}
    return {}


def run_production(
    command: list[str], data: bytes, environment: dict[str, str]
) -> tuple[int, bytes, str | None]:
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            start_new_session=True,
        )
    except OSError:
        return 1, b"{}", "launch_failed"
    try:
        output, _ = process.communicate(input=data, timeout=35)
        return process.returncode, output, None
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate(timeout=5)
        return 124, b"{}", "timeout"


def write_receipt(owner: Path, receipt: dict) -> None:
    for index in range(MAX_RECEIPTS):
        path = owner / f"receipt-{index:03d}.json"
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        os.close(descriptor)
        atomic_write(path, json_bytes(receipt))
        return


def route_hook(data: bytes, home: Path, owner: Path) -> tuple[int, bytes]:
    payload = json.loads(data)
    manifest = load_manifest(owner, home)
    tool = payload.get("tool_name", "") if isinstance(payload, dict) else ""
    tool_input = payload.get("tool_input", {}) if isinstance(payload, dict) else {}
    assignment = next(
        (
            tool_input[field]
            for field in ("prompt", "description", "message")
            if isinstance(tool_input, dict)
            and isinstance(tool_input.get(field), str)
            and tool_input[field].strip()
        ),
        "",
    )
    if (
        manifest["state"] != "installed"
        or not isinstance(tool, str)
        or not (tool.lower() == "agent" or tool.lower().endswith("spawn_agent"))
        or manifest["marker"] not in assignment
    ):
        return 0, b"{}"
    environment = without_routing_environment(dict(os.environ))
    environment["SMART_ROUTER_CONFIG_VERSION"] = "subagent_only_v1"
    environment["CODEX_HOME"] = str(home)
    command = [
        manifest["ug_binary"],
        "codex-router-hook",
        "route-subagent",
        "--host",
        manifest["workspace"],
        "--profile",
        manifest["profile"],
    ]
    if manifest["workspace_id"]:
        command.extend(["--workspace-id", manifest["workspace_id"]])
    for model in manifest["models"]:
        command.extend(["--model", model])
    returncode, output, failure = run_production(command, data, environment)
    try:
        response = json.loads(output) if output.strip() else {}
        updated = response.get("hookSpecificOutput", {}).get("updatedInput", {})
    except (ValueError, AttributeError):
        updated = {}
    receipt = {
        "session_id": identifier(payload.get("session_id")),
        "tool_use_id": identifier(payload.get("tool_use_id")),
        "original_model": identifier(tool_input.get("model")),
        "updated_model": identifier(updated.get("model")) if isinstance(updated, dict) else None,
        "assignment_sha256": digest(assignment.encode()),
        "assignment_length": len(assignment),
        "returncode": returncode,
        "failure": failure,
        "at": time.time(),
        **transcript_metadata(payload, home),
    }
    try:
        write_receipt(owner, receipt)
    except OSError:
        print("Probe receipt unavailable; production hook result preserved", file=sys.stderr)
    return returncode, output


def relevant_decisions(path: Path, receipts: list[dict]) -> list[dict]:
    matches = {
        (
            receipt.get("session_id"),
            receipt.get("tool_use_id"),
            receipt.get("assignment_sha256"),
            receipt.get("assignment_length"),
        )
        for receipt in receipts
        if receipt.get("session_id") and receipt.get("tool_use_id")
    }
    if not path.is_file():
        return []
    with path.open("rb") as source:
        size = source.seek(0, os.SEEK_END)
        source.seek(max(0, size - MAX_FILE_BYTES))
        if size > MAX_FILE_BYTES:
            source.readline()
        lines = source.read(MAX_FILE_BYTES).splitlines()
    decisions = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if (
            not isinstance(record, dict)
            or (
                identifier(record.get("session_id")),
                identifier(record.get("tool_use_id")),
                identifier(record.get("task_sha256")),
                record.get("task_length") if isinstance(record.get("task_length"), int) else None,
            )
            not in matches
        ):
            continue
        decisions.append(
            {
                key: identifier(record.get(key))
                for key in (
                    "decision_id",
                    "session_id",
                    "tool_use_id",
                    "router_model",
                    "requested_model",
                )
            }
        )
    return decisions[-MAX_RECEIPTS:]


def safe_receipt(record: dict) -> dict:
    receipt = {
        key: identifier(record.get(key))
        for key in (
            "session_id",
            "tool_use_id",
            "original_model",
            "updated_model",
            "model_provider",
        )
    }
    assignment_hash = record.get("assignment_sha256")
    receipt["assignment_sha256"] = (
        assignment_hash
        if isinstance(assignment_hash, str) and re.fullmatch(r"[0-9a-f]{64}", assignment_hash)
        else None
    )
    for key in ("assignment_length", "returncode"):
        receipt[key] = record.get(key) if type(record.get(key)) is int else None
    receipt["at"] = record.get("at") if type(record.get("at")) in (int, float) else None
    receipt["failure"] = (
        record.get("failure") if record.get("failure") in ("launch_failed", "timeout") else None
    )
    originator = record.get("originator")
    receipt["originator"] = (
        originator
        if isinstance(originator, str) and re.fullmatch(r"[A-Za-z0-9 ._-]{1,64}", originator)
        else None
    )
    return receipt


def status(home: Path, owner: Path) -> dict:
    manifest = load_manifest(owner, home)
    receipts = []
    pending = 0
    for index in range(MAX_RECEIPTS):
        path = owner / f"receipt-{index:03d}.json"
        if path.is_file():
            data = read_bytes(path)
            if not data:
                pending += 1
                continue
            record = json.loads(data)
            if isinstance(record, dict):
                receipts.append(safe_receipt(record))
    current = current_hooks(home)
    return {
        "state": manifest["state"],
        "hook_file_matches_install": current is not None
        and digest(current) == manifest["installed_sha256"],
        "receipts": receipts,
        "decisions": relevant_decisions(
            Path.home() / ".ucode/codex-smart-routing-decisions.jsonl", receipts
        ),
        "receipt_limit_reached": len(receipts) == MAX_RECEIPTS,
        "pending_receipts": pending,
        "inference_verified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("install", "status", "restore", "_hook"):
        command = commands.add_parser(name)
        command.add_argument(
            "--codex-home",
            type=Path,
            default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
        )
        command.add_argument("--probe-dir", type=Path)
        if name == "install":
            command.add_argument("--workspace", required=True)
            command.add_argument("--workspace-id")
            command.add_argument("--profile", required=True)
            command.add_argument("--model", action="append", required=True)
            command.add_argument("--requested-model")
            command.add_argument("--ug-binary", type=Path, required=True)
    args = parser.parse_args()
    home = args.codex_home.expanduser().resolve()
    owner = (args.probe_dir or home / OWNER_NAME).expanduser().absolute()
    if owner.is_symlink():
        parser.error("Probe directory must not be a symlink")
    try:
        if args.command == "_hook":
            data = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                sys.stdout.write("{}")
                return 0
            returncode, output = route_hook(data, home, owner)
            sys.stdout.buffer.write(output)
            return returncode
        result = (
            install(args, home, owner)
            if args.command == "install"
            else restore(home, owner)
            if args.command == "restore"
            else status(home, owner)
        )
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError) as error:
        if args.command == "_hook":
            sys.stdout.write("{}")
            return 1
        parser.exit(1, f"Probe refused: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
