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
DIAGNOSE_FILE_LIMIT = 64
DIAGNOSE_DIRECTORY_LIMIT = 512
DIAGNOSE_BYTE_LIMIT = 16_000_000
SAFE_ID = re.compile(r"[A-Za-z0-9_.:/\[\]-]{1,256}\Z")
OWNER_NAME = "codex-desktop-routing-probe"
LEGACY_OBSERVER_HASHES = {"96773b370beefefbdade5b3667930cb4f1cebef99a793b76c75406f79fc70e36"}
ARGUMENT_FIELDS = (
    "prompt",
    "description",
    "message",
    "items",
    "task_name",
    "model",
    "reasoning_effort",
    "agent_type",
    "fork_turns",
    "fork_context",
)
VALUE_TYPES = {"null", "string", "array", "object", "boolean", "number"}
STRING_ENCODINGS = {
    "empty",
    "fernet_like",
    "redacted_placeholder",
    "json_encoded_string",
    "json_encoded_object",
    "json_encoded_array",
    "text_candidate",
}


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
    observer = Path(__file__).read_bytes()
    atomic_write(owner / "probe.py", observer)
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
        "observer_sha256": digest(observer),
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


def verify_probe_unchanged(home: Path, owner: Path, manifest: dict) -> None:
    current = current_hooks(home)
    if (
        manifest["state"] != "installed"
        or current is None
        or digest(current) != manifest["installed_sha256"]
        or stat.S_IMODE((home / "hooks.json").stat().st_mode) != manifest["original_mode"]
    ):
        raise ValueError("Installed hooks changed; refusing observer update")
    if digest(read_bytes(owner / "hooks.original")) != manifest["original_sha256"]:
        raise ValueError("Original hook snapshot changed; refusing observer update")


def exclusive_snapshot(path: Path, data: bytes) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def upgrade(home: Path, owner: Path, rollback: bool = False) -> dict:
    manifest_bytes = read_bytes(owner / "manifest.json")
    manifest = load_manifest(owner, home)
    verify_probe_unchanged(home, owner, manifest)
    observer_path = owner / "probe.py"
    current = read_bytes(observer_path)
    backup = owner / "observer.before-upgrade.py"
    upgrade_path = owner / "observer-upgrade.json"
    if rollback:
        state = json.loads(read_bytes(upgrade_path))
        replacement = read_bytes(backup)
        if (
            state["manifest_sha256"] != digest(manifest_bytes)
            or state["after_sha256"] != digest(current)
            or state["before_sha256"] != digest(replacement)
        ):
            raise ValueError("Observer or upgrade state changed; refusing rollback")
        mode = state["mode"]
    else:
        if upgrade_path.exists() or backup.exists():
            raise ValueError("Observer upgrade snapshot already exists; refusing overwrite")
        expected = manifest.get("observer_sha256")
        if digest(current) != expected and not (
            expected is None and digest(current) in LEGACY_OBSERVER_HASHES
        ):
            raise ValueError(
                "Observer is not the recorded probe or verified legacy copy; refusing overwrite"
            )
        replacement = Path(__file__).read_bytes()
        mode = stat.S_IMODE(observer_path.stat().st_mode)
        state = {
            "manifest_sha256": digest(manifest_bytes),
            "before_sha256": digest(current),
            "after_sha256": digest(replacement),
            "mode": mode,
        }
        exclusive_snapshot(backup, current)
        exclusive_snapshot(upgrade_path, json_bytes(state))
    verify_probe_unchanged(home, owner, manifest)
    if (
        read_bytes(observer_path) != current
        or read_bytes(owner / "manifest.json") != manifest_bytes
        or stat.S_IMODE(observer_path.stat().st_mode) != mode
    ):
        raise ValueError("Probe changed during update preparation; refusing overwrite")
    atomic_write(observer_path, replacement, mode)
    return {
        "observer_rolled_back" if rollback else "observer_upgraded": True,
        "hooks_unchanged": True,
        "original_hook_snapshot_preserved": True,
        "observer_backup_retained": True,
    }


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


def write_receipt(owner: Path, receipt: dict) -> Path | None:
    for index in range(MAX_RECEIPTS):
        path = owner / f"receipt-{index:03d}.json"
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        os.close(descriptor)
        atomic_write(path, json_bytes(receipt))
        return path
    return None


def value_structure(value) -> dict:
    kind = (
        "null"
        if value is None
        else "boolean"
        if isinstance(value, bool)
        else "string"
        if isinstance(value, str)
        else "object"
        if isinstance(value, dict)
        else "array"
        if isinstance(value, list)
        else "number"
    )
    result = {"type": kind}
    if isinstance(value, str):
        if not value.strip():
            encoding = "empty"
        elif re.fullmatch(r"gAAAAA[A-Za-z0-9_-]+={0,2}", value):
            encoding = "fernet_like"
        elif value.strip() in ("[plaintext arguments]", "[redacted]", "<redacted>"):
            encoding = "redacted_placeholder"
        else:
            decoded = None
            if value.lstrip().startswith(('"', "{", "[")):
                try:
                    decoded = json.loads(value)
                except ValueError:
                    pass
            encoding = (
                "json_encoded_string"
                if isinstance(decoded, str)
                else "json_encoded_object"
                if isinstance(decoded, dict)
                else "json_encoded_array"
                if isinstance(decoded, list)
                else "text_candidate"
            )
        result["encoding"] = encoding
    return result


def argument_structure(arguments: dict) -> dict:
    return {
        field: value_structure(arguments[field]) for field in ARGUMENT_FIELDS if field in arguments
    }


def safe_structure(value) -> dict:
    if not isinstance(value, dict):
        return {}
    result = {}
    for field in ARGUMENT_FIELDS:
        descriptor = value.get(field)
        if (
            not isinstance(descriptor, dict)
            or not isinstance(descriptor.get("type"), str)
            or descriptor["type"] not in VALUE_TYPES
        ):
            continue
        result[field] = {"type": descriptor["type"]}
        if (
            isinstance(descriptor.get("encoding"), str)
            and descriptor["encoding"] in STRING_ENCODINGS
        ):
            result[field]["encoding"] = descriptor["encoding"]
    return result


def routing_assignment(arguments: dict) -> str | None:
    for field in ("prompt", "description", "message"):
        value = arguments.get(field)
        if not isinstance(value, str):
            continue
        encoding = value_structure(value)["encoding"]
        if encoding in ("empty", "fernet_like"):
            continue
        return value if encoding == "text_candidate" else None
    return None


def route_hook(data: bytes, home: Path, owner: Path) -> tuple[int, bytes]:
    payload = json.loads(data)
    manifest = load_manifest(owner, home)
    tool = payload.get("tool_name", "") if isinstance(payload, dict) else ""
    tool_input = payload.get("tool_input", {}) if isinstance(payload, dict) else {}
    if not isinstance(tool_input, dict):
        return 0, b"{}"
    assignment = routing_assignment(tool_input)
    scope_matches = [
        name
        for name, value in (
            ("assignment", assignment),
            ("task_name", tool_input.get("task_name")),
            ("items", tool_input.get("items")),
        )
        if marker_present(value, manifest["marker"])
    ]
    if (
        manifest["state"] != "installed"
        or not isinstance(tool, str)
        or not (tool.lower() == "agent" or tool.lower().endswith("spawn_agent"))
        or not scope_matches
    ):
        return 0, b"{}"
    receipt = {
        "session_id": identifier(payload.get("session_id")),
        "tool_use_id": identifier(payload.get("tool_use_id")),
        "tool_name": identifier(tool),
        "original_model": identifier(tool_input.get("model")),
        "updated_model": None,
        "assignment_sha256": digest(assignment.encode()) if assignment is not None else None,
        "assignment_length": len(assignment) if assignment is not None else None,
        "hook_invoked": True,
        "production_attempted": assignment is not None,
        "phase": "forwarding_to_ug" if assignment is not None else "skipped_no_plaintext_candidate",
        "scope_matches": scope_matches,
        "argument_structure": argument_structure(tool_input),
        "returncode": None,
        "failure": None,
        "at": time.time(),
        **transcript_metadata(payload, home),
    }
    try:
        receipt_path = write_receipt(owner, receipt)
    except OSError:
        receipt_path = None
        print("Probe observation unavailable", file=sys.stderr)
    if assignment is None:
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
    receipt.update(
        phase="production_returned",
        returncode=returncode,
        failure=failure,
        updated_model=identifier(updated.get("model")) if isinstance(updated, dict) else None,
    )
    if receipt_path is not None:
        try:
            atomic_write(receipt_path, json_bytes(receipt))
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
            "tool_name",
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
    for key in ("hook_invoked", "production_attempted"):
        receipt[key] = record.get(key) if type(record.get(key)) is bool else None
    receipt["phase"] = (
        record.get("phase")
        if record.get("phase")
        in ("forwarding_to_ug", "production_returned", "skipped_no_plaintext_candidate")
        else None
    )
    scopes = record.get("scope_matches")
    receipt["scope_matches"] = [
        scope
        for scope in ("assignment", "task_name", "items")
        if isinstance(scopes, list) and scope in scopes
    ]
    receipt["argument_structure"] = safe_structure(record.get("argument_structure"))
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


def rollout_records(path: Path, byte_limit: int) -> tuple[list[dict], int, bool]:
    with path.open("rb") as source:
        size = source.seek(0, os.SEEK_END)
        source.seek(0)
        if size <= byte_limit:
            data = source.read(byte_limit)
            lines = data.splitlines()
        else:
            header = source.read(min(65_536, byte_limit // 2))
            source.seek(size - (byte_limit - len(header)))
            tail = source.read(byte_limit - len(header))
            data = header + tail
            lines = header.splitlines()[:-1] + tail.splitlines()[1:]
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(record, dict)
            and isinstance(record.get("type"), str)
            and isinstance(record.get("payload"), dict)
        ):
            records.append(record)
    return records, len(data), size > byte_limit


def marker_present(value, marker: str) -> bool:
    if isinstance(value, str):
        return marker in value
    if isinstance(value, list):
        return any(marker_present(part, marker) for part in value)
    if isinstance(value, dict):
        return any(marker_present(part, marker) for part in value.values())
    return False


def native_arguments(value) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def native_error_classification(value) -> str | None:
    text = value if isinstance(value, str) else json.dumps(value)
    if re.search(r"\bmodel\b[^\n]{0,300}\b(?:unavailable|not available)\b", text, re.IGNORECASE):
        return "reported_model_unavailable"
    if re.search(r"\b(?:hook|PreToolUse)\b[^\n]{0,100}\b(?:blocked|denied)\b", text, re.IGNORECASE):
        return "reported_hook_block"
    return None


def native_rollout_summary(records: list[dict], marker: str) -> dict:
    metadata = next(
        (record["payload"] for record in records if record["type"] == "session_meta"), {}
    )
    source = metadata.get("source")
    subagent = source.get("subagent", {}) if isinstance(source, dict) else {}
    spawn = subagent.get("thread_spawn", {}) if isinstance(subagent, dict) else {}
    calls = {}
    active = False
    user_marker = False
    any_marker = False
    models = set()
    versions = set()
    completed_turns = 0
    current_model = None
    current_version = None
    for record in records:
        payload = record["payload"]
        contains_marker = marker_present(payload, marker)
        any_marker |= contains_marker
        if record["type"] == "event_msg" and payload.get("type") == "task_started":
            current_model = None
            current_version = None
        is_user = (record["type"] == "event_msg" and payload.get("type") == "user_message") or (
            record["type"] == "response_item"
            and payload.get("type") == "message"
            and payload.get("role") == "user"
        )
        if is_user:
            active = contains_marker
            user_marker |= contains_marker
            if active and current_model:
                models.add(current_model)
            if active and current_version:
                versions.add(current_version)
        if record["type"] == "turn_context":
            current_model = identifier(payload.get("model"))
            current_version = (
                payload.get("multi_agent_version")
                if payload.get("multi_agent_version") in ("v1", "v2", "disabled")
                else None
            )
        if record["type"] == "turn_context" and (active or bool(subagent)):
            model = identifier(payload.get("model"))
            if model:
                models.add(model)
            if payload.get("multi_agent_version") in ("v1", "v2", "disabled"):
                versions.add(payload["multi_agent_version"])
        if (
            record["type"] == "event_msg"
            and payload.get("type") == "task_complete"
            and (active or bool(subagent))
        ):
            completed_turns += 1
        if record["type"] != "response_item":
            continue
        if payload.get("type") == "function_call" and (active or contains_marker):
            parsed_arguments = native_arguments(payload.get("arguments"))
            arguments = parsed_arguments or {}
            name = identifier(payload.get("name"))
            namespace = identifier(payload.get("namespace"))
            if namespace and name:
                name = namespace + "." + name
            call_id = identifier(payload.get("call_id"))
            is_spawn = bool(
                name and (name.lower() == "agent" or name.lower().endswith("spawn_agent"))
            )
            assignment = routing_assignment(arguments)
            plaintext = assignment or ""
            scoped = (
                marker in plaintext
                or marker_present(arguments.get("task_name"), marker)
                or marker_present(arguments.get("items"), marker)
            )
            key = call_id or f"unidentified-{len(calls)}"
            calls[key] = {
                "tool_name": name,
                "call_id": call_id,
                "event_type": "function_call",
                "is_spawn_tool": is_spawn,
                "supplied_model": identifier(arguments.get("model")),
                "expected_hook_name": "spawn_agent" if is_spawn else None,
                "marker_in_plaintext_assignment": marker in plaintext,
                "marker_in_items": marker_present(arguments.get("items"), marker),
                "marker_in_task_name": marker_present(arguments.get("task_name"), marker),
                "encrypted_arguments_present": bool(payload.get("encrypted_function_args")),
                "encrypted_arguments_state": "absent"
                if "encrypted_function_args" not in payload
                else "null"
                if payload["encrypted_function_args"] is None
                else "empty_array"
                if payload["encrypted_function_args"] == []
                else "nonempty_array"
                if isinstance(payload["encrypted_function_args"], list)
                else "other_type",
                "argument_structure": argument_structure(arguments),
                "arguments_representation": "json_object"
                if parsed_arguments is not None
                else "unavailable_or_redacted",
                "probe_scope_matches_visible_arguments": is_spawn and scoped
                if parsed_arguments is not None
                else None,
                "probe_guard_matches_visible_arguments": is_spawn
                and scoped
                and assignment is not None
                if parsed_arguments is not None
                else None,
                "response_status": "not_observed",
                "error_classification": None,
            }
        elif payload.get("type") == "function_call_output":
            call_id = identifier(payload.get("call_id"))
            if call_id not in calls:
                continue
            call = calls[call_id]
            call["response_status"] = "observed"
            if payload.get("status") in (
                "completed",
                "failed",
                "cancelled",
                "rejected",
                "interrupted",
            ):
                call["response_status"] = payload["status"]
            if type(payload.get("success")) is bool:
                call["response_success"] = payload["success"]
            call["error_classification"] = native_error_classification(payload.get("output"))
    originator = metadata.get("originator")
    return {
        "session_id": identifier(metadata.get("id")),
        "originator": originator
        if isinstance(originator, str) and re.fullmatch(r"[A-Za-z0-9 ._-]{1,64}", originator)
        else None,
        "model_provider": identifier(metadata.get("model_provider")),
        "parent_thread_id": identifier(spawn.get("parent_thread_id"))
        if isinstance(spawn, dict)
        else None,
        "is_child": bool(subagent),
        "metadata_available": bool(identifier(metadata.get("id"))),
        "marker_observed": any_marker,
        "marker_in_user_message": user_marker,
        "observed_context_models": sorted(models)[:16],
        "observed_multi_agent_versions": sorted(versions),
        "task_complete_events": completed_turns,
        "may_include_inherited_history": bool(subagent),
        "tool_events": list(calls.values())[-MAX_RECEIPTS:],
        "tool_events_limited": len(calls) > MAX_RECEIPTS,
    }


def diagnose(home: Path, owner: Path) -> dict:
    manifest = load_manifest(owner, home)
    marker = manifest.get("marker")
    if not isinstance(marker, str) or not re.fullmatch(r"ug_probe_[0-9a-f]{6}", marker):
        raise ValueError("Probe marker is invalid")
    root = (home / "sessions").resolve()
    summaries = []
    files_read = 0
    bytes_read = 0
    directories_seen = 0
    unreadable = 0
    truncated = False
    for directory, directories, filenames in os.walk(root, followlinks=False):
        directories_seen += 1
        if directories_seen > DIAGNOSE_DIRECTORY_LIMIT:
            truncated = True
            break
        directories[:] = sorted(
            (name for name in directories if not (Path(directory) / name).is_symlink()),
            reverse=True,
        )
        for filename in sorted(filenames, reverse=True):
            if not filename.endswith(".jsonl"):
                continue
            if files_read >= DIAGNOSE_FILE_LIMIT or bytes_read >= DIAGNOSE_BYTE_LIMIT:
                truncated = True
                break
            path = Path(directory) / filename
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                continue
            files_read += 1
            try:
                records, count, partial = rollout_records(
                    path, min(MAX_FILE_BYTES, DIAGNOSE_BYTE_LIMIT - bytes_read)
                )
            except OSError:
                unreadable += 1
                continue
            bytes_read += count
            truncated |= partial
            summaries.append(native_rollout_summary(records, marker))
        if files_read >= DIAGNOSE_FILE_LIMIT or bytes_read >= DIAGNOSE_BYTE_LIMIT:
            truncated = True
            break
    parents = [
        summary
        for summary in summaries
        if summary["marker_observed"] and summary["metadata_available"] and not summary["is_child"]
    ]
    parent_ids = {summary["session_id"] for summary in parents if summary["session_id"]}
    children = [
        summary
        for summary in summaries
        if summary["is_child"] and summary["parent_thread_id"] in parent_ids
    ]
    return {
        "marker_matching_parent_found": bool(parents),
        "parents": parents[:8],
        "children": children[:16],
        "files_read": files_read,
        "bytes_read": bytes_read,
        "scan_limited_or_partial": truncated or len(parents) > 8 or len(children) > 16,
        "unreadable_files": unreadable,
        "inference_verified": False,
        "no_match_reason": None
        if parents
        else "no_marker_matching_parent_in_scanned_rollouts"
        if root.is_dir()
        else "rollout_directory_missing",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "install",
        "status",
        "restore",
        "upgrade",
        "rollback-upgrade",
        "diagnose",
        "_hook",
    ):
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
            else diagnose(home, owner)
            if args.command == "diagnose"
            else upgrade(home, owner, rollback=args.command == "rollback-upgrade")
            if args.command in ("upgrade", "rollback-upgrade")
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
