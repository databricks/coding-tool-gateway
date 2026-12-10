import base64
import hashlib
import json
import os
import re
import runpy
import shutil
import signal
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from controls import (
    NEW_TASK_PAGE,
    claude_unavailable_details,
    first_label_with_prefix,
    matches_labels,
    model_option_label,
)
from diagnostics import ProbeStopped, record_prompt_failure, redact
from startup_contract import (
    MAX_STARTUP_ATTEMPTS,
    NATIVE_LOG_BASENAMES,
    STARTUP_RECORD_SCHEMA_VERSION,
    native_log_basename,
)
from terminal import PROBE_TIMEOUT_SECONDS

from ucode.os_compatibility import subprocess_cross_os as process

desktop_model_id = runpy.run_path(
    str(Path(__file__).parents[3] / "tests/integration/utils/model_discovery.py")
)["claude_desktop_model_id"]

MODEL = os.environ.get("UG_COWORK_MODEL") or "system.ai.claude-haiku-4-5"
PROVIDER = os.environ.get("UG_COWORK_PROVIDER", "")
RELAY = os.environ.get("UG_COWORK_RELAY") == "true"
MCP_SERVICE = (
    json.loads((Path(__file__).parents[1] / "task-fixture.json").read_text())["mcpService"]
    if os.environ.get("UG_COWORK_MCP") == "true"
    else ""
)
DESKTOP_PROFILE = Path(
    "Library/Application Support/Claude-3p/configLibrary/5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json"
)
MODEL_LABEL_SUFFIXES = ("", " Extended", " Low", " Medium", " High", " Max")
EXIT_BUSY_TIMEOUT_SECONDS = 90
# A guest connection timeout can make Desktop reinstall the workspace and quit.
VM_LOG = Path("Library/Logs/Claude-3p/cowork_vm_node.log")
VM_RESTART_MARKER = "[VM:start] Auto-reinstalling workspace after startup failure"
VM_RESTART_GRACE_SECONDS = 120
VM_LOG_MAX_BYTES = 4 * 1024 * 1024
VM_LOG_EVENT_LIMIT = 64
VM_STARTUP_TIMEOUT_SECONDS = 600
CLOCK_SNAPSHOT_MAX_SPAN_NS = 10_000_000
CLOCK_DRIFT_TOLERANCE_PPM = 500
CLOCK_DRIFT_BASE_TOLERANCE_NS = 1_000_000
VM_LOG_PROOF_REASONS = {
    "verified",
    "opened_file_stat_unavailable",
    "path_file_stat_unavailable",
    "parent_stat_unavailable",
    "log_missing_at_observation",
    "log_unreadable_at_observation",
    "checkpoint_absence_unproven",
    "checkpoint_parent_unavailable",
    "checkpoint_parent_not_directory",
    "checkpoint_clock_unavailable",
    "checkpoint_clock_invalid",
    "observation_clock_unavailable",
    "observation_clock_invalid",
    "monotonic_clock_regressed",
    "wall_clock_rollback",
    "wall_monotonic_clock_gap",
    "checkpoint_time_mismatch",
    "checkpoint_parent_identity_unavailable",
    "birthtime_unavailable",
    "birthtime_before_checkpoint",
    "birthtime_after_observation",
    "observed_parent_not_directory",
    "parent_identity_mismatch",
    "opened_file_not_regular",
    "path_file_not_regular",
    "file_identity_mismatch",
}
VM_LOG_PROOF_ABSENCE_REASONS = {
    "parent_unavailable",
    "parent_not_directory",
    "clock_unavailable",
    "recorded",
    "unknown",
}
VM_LOG_PROOF_MAX_INTEGER = 2**64 - 1
ROUTING_BOOTSTRAP_ENV = "UG_COWORK_ROUTING_BOOTSTRAP"
VM_EVENT_TYPES = {
    "vm_start_beginning",
    "download_and_sdk_prepare_started",
    "download_and_sdk_prepare_completed",
    "rootfs_stale_cache_dropped",
    "rootfs_warm_cache_missing",
    "rootfs_compressed_cache_missing",
    "rootfs_download_started",
    "rootfs_decompress_started",
    "rootfs_checksum_validated",
    "rootfs_decompress_completed",
    "load_swift_api_started",
    "load_swift_api_completed",
    "stop_existing_vm_started",
    "stop_existing_vm_completed",
    "create_vm_config_started",
    "create_vm_config_completed",
    "create_network_started",
    "create_network_completed",
    "vm_boot_started",
    "vm_boot_completed",
    "guest_vsock_connect_started",
    "guest_vsock_connect_completed",
    "guest_ready_started",
    "guest_ready_completed",
    "guest_connection_wait",
    "guest_vsock_timeout",
    "startup_complete",
    "startup_failed",
    "auto_reinstall",
    "already_connected",
    "shutdown_started",
    "hvc0_attached",
    "hvc1_attached",
}
PROMPT = (
    "Reply with only the digits for forty-eight thousand two hundred thirteen. Do not use tools."
)
TEMP = Path(os.environ["RUNNER_TEMP"])
BASE_EVIDENCE = TEMP / "macos-cowork-evidence"
EVIDENCE = BASE_EVIDENCE


def save(name, text, *, directory=None):
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        safe_text = redact(text)
    else:
        safe_value = redact_json_value(value)
        safe_text = text if safe_value == value else json.dumps(safe_value)
    ((EVIDENCE if directory is None else directory) / name).write_text(safe_text)


def ui(*args, wait_until_enabled=True, timeout=45):
    if wait_until_enabled and args[0] in ("click", "type"):
        wait_for(args[1], enabled=True)
    result = process.run(
        [str(TEMP / "desktop-ui"), *args],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )
    if result.returncode:
        error = result.stderr.strip()
        if args[:2] == ("type", "Write your prompt to Claude") and error == (
            "Control unavailable: Write your prompt to Claude"
        ):
            try:
                capability = (
                    "inference"
                    if EVIDENCE == BASE_EVIDENCE
                    else EVIDENCE.name
                    if EVIDENCE.parent == BASE_EVIDENCE
                    else None
                )
                record_prompt_failure(result.stdout, EVIDENCE, BASE_EVIDENCE, capability)
            except ProbeStopped:
                raise
            except Exception:
                pass
        unavailable = claude_unavailable_details(error)
        if unavailable is not None:
            kind, ax_status = unavailable
            path = EVIDENCE / "accessibility-failures.jsonl"
            try:
                if not path.exists() or path.stat().st_size < 16_384:
                    event = {
                        "at": datetime.now(UTC).isoformat(),
                        "operation": args[0]
                        if args[0] in {"pid", "snapshot", "click", "click-last", "type"}
                        else "other",
                        "kind": kind,
                        "ax_status": ax_status,
                    }
                    with path.open("a", encoding="utf-8") as output:
                        output.write(json.dumps(event) + "\n")
            except ProbeStopped:
                raise
            except OSError:
                pass
        if args != ("click", "Show sidebar") or error not in {
            "AXPress failed for Show sidebar: -25202",
            "Control disabled: Show sidebar",
        }:
            raise RuntimeError(error)
        # Expansion can disable or invalidate the old toggle before the native call returns.
        try:
            wait_for("Hide sidebar", enabled=True, role="AXButton", timeout=timeout)
        except ProbeStopped:
            raise
        except (OSError, RuntimeError) as exc:
            raise RuntimeError(error) from exc
    return result.stdout


def redact_json_value(value):
    if isinstance(value, dict):
        return {redact(key): redact_json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_json_value(item) for item in value]
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (ValueError, RecursionError):
            return redact(value)
        if not isinstance(decoded, (dict, list)):
            return redact(value)
        redacted = redact_json_value(decoded)
        # Keep clean embedded JSON byte-for-byte; only re-encode when redaction changed it.
        return value if redacted == decoded else json.dumps(redacted)
    return value


def record_wait(condition, started, observation):
    state = redact_json_value(
        {
            "condition": condition,
            "elapsedSeconds": round(time.monotonic() - started, 1),
            "lastObservation": observation,
        }
    )
    (EVIDENCE / "wait-state.json").write_text(json.dumps(state, indent=2))
    print("Cowork wait: " + json.dumps(state)[:1000], flush=True)


def vm_restarts():
    try:
        return (Path.home() / VM_LOG).read_text(errors="replace").count(VM_RESTART_MARKER)
    except OSError:
        return 0


def vm_log_prefix_hash(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


def vm_log_clock_snapshot():
    try:
        wall_before_ns = time.time_ns()
        monotonic_ns = time.monotonic_ns()
        wall_after_ns = time.time_ns()
    except (AttributeError, OSError, OverflowError, RuntimeError, TypeError):
        return None
    if (
        type(wall_before_ns) is not int
        or type(monotonic_ns) is not int
        or type(wall_after_ns) is not int
        or wall_after_ns < wall_before_ns
        or wall_after_ns - wall_before_ns > CLOCK_SNAPSHOT_MAX_SPAN_NS
    ):
        return None
    return {
        "wallBeforeNs": wall_before_ns,
        "wallAfterNs": wall_after_ns,
        "monotonicNs": monotonic_ns,
    }


def vm_log_checkpoint(log):
    try:
        parent = log.parent.stat()
    except OSError:
        parent = None
    try:
        with log.open("rb") as source:
            data = source.read(VM_LOG_MAX_BYTES + 1)
    except FileNotFoundError:
        absence_proof = None
        clock_snapshot = vm_log_clock_snapshot()
        if parent is None:
            absence_proof_reason = "parent_unavailable"
        elif not stat.S_ISDIR(parent.st_mode):
            absence_proof_reason = "parent_not_directory"
        elif clock_snapshot is None:
            absence_proof_reason = "clock_unavailable"
        else:
            absence_proof_reason = "recorded"
            absence_proof = {
                "checkedAtNs": clock_snapshot["wallAfterNs"],
                "clockSnapshot": clock_snapshot,
                "parentDevice": parent.st_dev,
                "parentInode": parent.st_ino,
            }
        return {
            "status": "missing_at_checkpoint",
            "offset": 0,
            "prefixHash": "",
            "absenceProof": absence_proof,
            "absenceProofReason": absence_proof_reason,
        }
    except OSError:
        return {"status": "unreadable_at_checkpoint", "offset": 0, "prefixHash": ""}
    if len(data) > VM_LOG_MAX_BYTES:
        return {"status": "too_large_at_checkpoint", "offset": 0, "prefixHash": ""}
    return {
        "status": "checkpointed",
        "offset": len(data),
        "prefixHash": vm_log_prefix_hash(data),
    }


def vm_log_checkpoint_for_launch(log):
    prepare_vm_log_parent(log)
    return vm_log_checkpoint(log)


def prepare_vm_log_parent(log):
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RuntimeError("Could not prepare native VM log directory") from exc


def vm_log_clock_rejection(checkpoint_snapshot, observation_snapshot):
    required_fields = {"wallBeforeNs", "wallAfterNs", "monotonicNs"}

    def valid(snapshot):
        return (
            isinstance(snapshot, dict)
            and set(snapshot) == required_fields
            and all(type(snapshot[field]) is int for field in required_fields)
            and snapshot["wallAfterNs"] >= snapshot["wallBeforeNs"]
            and snapshot["wallAfterNs"] - snapshot["wallBeforeNs"] <= CLOCK_SNAPSHOT_MAX_SPAN_NS
        )

    if not isinstance(checkpoint_snapshot, dict):
        return "checkpoint_clock_unavailable"
    if not valid(checkpoint_snapshot):
        return "checkpoint_clock_invalid"
    if not isinstance(observation_snapshot, dict):
        return "observation_clock_unavailable"
    if not valid(observation_snapshot):
        return "observation_clock_invalid"
    monotonic_elapsed_ns = observation_snapshot["monotonicNs"] - checkpoint_snapshot["monotonicNs"]
    wall_elapsed_ns = observation_snapshot["wallAfterNs"] - checkpoint_snapshot["wallAfterNs"]
    if monotonic_elapsed_ns < 0:
        return "monotonic_clock_regressed"
    if wall_elapsed_ns < 0:
        return "wall_clock_rollback"
    tolerance_ns = (
        CLOCK_DRIFT_BASE_TOLERANCE_NS
        + monotonic_elapsed_ns * CLOCK_DRIFT_TOLERANCE_PPM // 1_000_000
        + checkpoint_snapshot["wallAfterNs"]
        - checkpoint_snapshot["wallBeforeNs"]
        + observation_snapshot["wallAfterNs"]
        - observation_snapshot["wallBeforeNs"]
    )
    if abs(wall_elapsed_ns - monotonic_elapsed_ns) > tolerance_ns:
        return "wall_monotonic_clock_gap"
    return None


def vm_log_clocks_continuous(checkpoint_snapshot, observation_snapshot):
    return vm_log_clock_rejection(checkpoint_snapshot, observation_snapshot) is None


def vm_log_creation_proof(
    checkpoint,
    file_stat=None,
    path_stat=None,
    parent_stat=None,
    observation_snapshot=None,
    rejection_reason=None,
):
    absence_proof = checkpoint.get("absenceProof")
    if not isinstance(absence_proof, dict):
        absence_proof = {}

    def integer(value):
        return value if type(value) is int else None

    def clock_values(snapshot):
        if not isinstance(snapshot, dict):
            return None
        return {
            name: integer(snapshot.get(name))
            for name in ("wallBeforeNs", "wallAfterNs", "monotonicNs")
        }

    def attribute(stat_result, name):
        return integer(getattr(stat_result, name, None)) if stat_result is not None else None

    checkpoint_clock = clock_values(absence_proof.get("clockSnapshot"))
    observation_clock = clock_values(observation_snapshot)
    absence_reason = checkpoint.get("absenceProofReason")
    if absence_reason not in {
        "parent_unavailable",
        "parent_not_directory",
        "clock_unavailable",
        "recorded",
    }:
        absence_reason = "unknown"
    birthtime_ns = attribute(file_stat, "st_birthtime_ns")
    if birthtime_ns is None and file_stat is not None:
        birthtime = getattr(file_stat, "st_birthtime", None)
        if isinstance(birthtime, (int, float)):
            birthtime_ns = int(birthtime * 1_000_000_000)
    opened_mode = attribute(file_stat, "st_mode")
    path_mode = attribute(path_stat, "st_mode")
    parent_mode = attribute(parent_stat, "st_mode")
    record = {
        "status": "rejected",
        "reason": "checkpoint_absence_unproven",
        "checkpointAbsenceReason": absence_reason,
        "checkpointClock": checkpoint_clock,
        "observationClock": observation_clock,
        "checkedAtNs": integer(absence_proof.get("checkedAtNs")),
        "birthtimeNs": birthtime_ns,
        "expectedParentDevice": integer(absence_proof.get("parentDevice")),
        "expectedParentInode": integer(absence_proof.get("parentInode")),
        "observedParentDevice": attribute(parent_stat, "st_dev"),
        "observedParentInode": attribute(parent_stat, "st_ino"),
        "parentIsDirectory": stat.S_ISDIR(parent_mode) if parent_mode is not None else None,
        "openedFileDevice": attribute(file_stat, "st_dev"),
        "openedFileInode": attribute(file_stat, "st_ino"),
        "openedFileIsRegular": stat.S_ISREG(opened_mode) if opened_mode is not None else None,
        "pathFileDevice": attribute(path_stat, "st_dev"),
        "pathFileInode": attribute(path_stat, "st_ino"),
        "pathFileIsRegular": stat.S_ISREG(path_mode) if path_mode is not None else None,
    }
    if rejection_reason is not None:
        record["reason"] = rejection_reason
    elif not isinstance(checkpoint.get("absenceProof"), dict):
        record["reason"] = {
            "parent_unavailable": "checkpoint_parent_unavailable",
            "parent_not_directory": "checkpoint_parent_not_directory",
            "clock_unavailable": "checkpoint_clock_unavailable",
        }.get(absence_reason, "checkpoint_absence_unproven")
    elif clock_rejection := vm_log_clock_rejection(
        absence_proof.get("clockSnapshot"), observation_snapshot
    ):
        record["reason"] = clock_rejection
    elif record["checkedAtNs"] != (checkpoint_clock or {}).get("wallAfterNs"):
        record["reason"] = "checkpoint_time_mismatch"
    elif any(record[field] is None for field in ("expectedParentDevice", "expectedParentInode")):
        record["reason"] = "checkpoint_parent_identity_unavailable"
    elif birthtime_ns is None:
        record["reason"] = "birthtime_unavailable"
    elif birthtime_ns < record["checkedAtNs"]:
        record["reason"] = "birthtime_before_checkpoint"
    elif birthtime_ns > (observation_clock or {}).get("wallAfterNs", 0):
        record["reason"] = "birthtime_after_observation"
    elif parent_mode is None or not stat.S_ISDIR(parent_mode):
        record["reason"] = "observed_parent_not_directory"
    elif (record["observedParentDevice"], record["observedParentInode"]) != (
        record["expectedParentDevice"],
        record["expectedParentInode"],
    ):
        record["reason"] = "parent_identity_mismatch"
    elif opened_mode is None or not stat.S_ISREG(opened_mode):
        record["reason"] = "opened_file_not_regular"
    elif path_mode is None or not stat.S_ISREG(path_mode):
        record["reason"] = "path_file_not_regular"
    elif (record["openedFileDevice"], record["openedFileInode"]) != (
        record["pathFileDevice"],
        record["pathFileInode"],
    ):
        record["reason"] = "file_identity_mismatch"
    else:
        record["status"] = "proven"
        record["reason"] = "verified"
    record["proven"] = record["status"] == "proven"
    return record


def vm_log_created_after_missing_checkpoint(log, checkpoint, source):
    try:
        file_stat = os.fstat(source.fileno())
    except OSError:
        return vm_log_creation_proof(checkpoint, rejection_reason="opened_file_stat_unavailable")
    try:
        path_stat = log.lstat()
    except OSError:
        return vm_log_creation_proof(
            checkpoint, file_stat, rejection_reason="path_file_stat_unavailable"
        )
    try:
        parent_stat = log.parent.stat()
    except OSError:
        return vm_log_creation_proof(
            checkpoint, file_stat, path_stat, rejection_reason="parent_stat_unavailable"
        )
    observation_snapshot = vm_log_clock_snapshot()
    return vm_log_creation_proof(
        checkpoint, file_stat, path_stat, parent_stat, observation_snapshot
    )


def vm_event_summary(log, checkpoint):
    if checkpoint is None:
        return {
            "status": "not_checkpointed",
            "events": [],
            "note": "No launch checkpoint exists; VM startup timing is unknown.",
        }
    if checkpoint["status"] not in {"checkpointed", "missing_at_checkpoint"}:
        return {
            "status": checkpoint["status"],
            "events": [],
            "note": "The VM log could not be checkpointed within the bounded read.",
        }
    launch_log_proof = None
    try:
        with log.open("rb") as source:
            data = source.read(VM_LOG_MAX_BYTES + 1)
            launch_log_proven = checkpoint["status"] == "checkpointed"
            if checkpoint["status"] == "missing_at_checkpoint":
                launch_log_proof = vm_log_created_after_missing_checkpoint(log, checkpoint, source)
                launch_log_proven = launch_log_proof["proven"]
    except FileNotFoundError:
        result = {
            "status": "missing",
            "events": [],
            "note": "No VM log was available; startup may not have begun or the log may be unavailable.",
        }
        if checkpoint["status"] == "missing_at_checkpoint":
            result["launchLogProof"] = vm_log_creation_proof(
                checkpoint,
                observation_snapshot=vm_log_clock_snapshot(),
                rejection_reason="log_missing_at_observation",
            )
        return result
    except OSError:
        result = {"status": "unreadable", "events": [], "note": "The VM log could not be read."}
        if checkpoint["status"] == "missing_at_checkpoint":
            result["launchLogProof"] = vm_log_creation_proof(
                checkpoint,
                observation_snapshot=vm_log_clock_snapshot(),
                rejection_reason="log_unreadable_at_observation",
            )
        return result
    if len(data) > VM_LOG_MAX_BYTES:
        result = {
            "status": "too_large",
            "events": [],
            "note": "The VM log exceeded the read limit.",
        }
        if launch_log_proof is not None:
            result["launchLogProof"] = launch_log_proof
        return result
    offset = checkpoint["offset"]
    if checkpoint["status"] == "checkpointed" and (
        offset > len(data) or vm_log_prefix_hash(data[:offset]) != checkpoint["prefixHash"]
    ):
        return {
            "status": "rotated",
            "events": [],
            "note": "The log prefix changed; this timeline cannot be attributed to the probe.",
        }
    suffix = data[offset:]
    markers = (
        ("[VM:start] Beginning startup", "vm_start_beginning"),
        ("[VM:steps] download_and_sdk_prepare started", "download_and_sdk_prepare_started"),
        ("[VM:steps] download_and_sdk_prepare completed", "download_and_sdk_prepare_completed"),
        ("[downloadVM] Dropping stale rootfs.img cache (no origin)", "rootfs_stale_cache_dropped"),
        (
            "[warm] No warm file found for rootfs.img at current version",
            "rootfs_warm_cache_missing",
        ),
        ("[cache] No cached compressed file for rootfs.img", "rootfs_compressed_cache_missing"),
        ("rootfs.img not found, downloading...", "rootfs_download_started"),
        ("[cache] Decompressing rootfs.img", "rootfs_decompress_started"),
        ("rootfs.img checksum validated", "rootfs_checksum_validated"),
        ("rootfs.img decompression from cache completed", "rootfs_decompress_completed"),
        ("[VM:steps] load_swift_api started", "load_swift_api_started"),
        ("[VM:steps] load_swift_api completed", "load_swift_api_completed"),
        ("[VM:steps] stop_existing_vm started", "stop_existing_vm_started"),
        ("[VM:steps] stop_existing_vm completed", "stop_existing_vm_completed"),
        ("[VM:steps] create_vm_config started", "create_vm_config_started"),
        ("[VM:steps] create_vm_config completed", "create_vm_config_completed"),
        ("[VM:steps] create_network started", "create_network_started"),
        ("[VM:steps] create_network completed", "create_network_completed"),
        ("[VM:steps] vm_boot started", "vm_boot_started"),
        ("[VM:steps] vm_boot completed", "vm_boot_completed"),
        ("[VM:steps] guest_vsock_connect started", "guest_vsock_connect_started"),
        ("[VM:steps] guest_vsock_connect completed", "guest_vsock_connect_completed"),
        ("[VM:steps] guest_ready started", "guest_ready_started"),
        ("[VM:steps] guest_ready completed", "guest_ready_completed"),
        ("Still waiting for guest connection...", "guest_connection_wait"),
        ("Connection timeout after 60s", "guest_vsock_timeout"),
        ("[VM:start] Startup complete", "startup_complete"),
        ("[VM:start] Startup failed", "startup_failed"),
        (VM_RESTART_MARKER, "auto_reinstall"),
        ("[startVM] VM already connected", "already_connected"),
        ("[VM:shutdown] App quit, stopping VM", "shutdown_started"),
    )
    events = []
    for line in suffix.decode("utf-8", errors="replace").splitlines():
        try:
            datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        message = line[20:]
        event = next((name for marker, name in markers if marker in message), None)
        if event is None and "hvc0" in message and "attach" in message.lower():
            event = "hvc0_attached"
        elif event is None and "hvc1" in message and "attach" in message.lower():
            event = "hvc1_attached"
        if event:
            events.append({"at": line[:19], "event": event})
    event_types = list(dict.fromkeys(event["event"] for event in events))
    truncated = len(events) > VM_LOG_EVENT_LIMIT
    if truncated:
        half = VM_LOG_EVENT_LIMIT // 2
        events = [*events[:half], *events[-half:]]
    result = {
        "status": "available",
        "events": events,
        "eventTypes": event_types,
        "truncated": truncated,
        "launchLogProven": launch_log_proven,
    }
    if launch_log_proof is not None:
        result["launchLogProof"] = launch_log_proof
    if checkpoint["status"] == "missing_at_checkpoint" and not launch_log_proven:
        result["note"] = (
            "The log appeared after an absent checkpoint without verifiable file-creation evidence."
        )
    if not events:
        result["note"] = (
            "No allowlisted VM marker was observed; this does not prove startup did not begin."
        )
    return result


class NativeGuestStartupTimeout(RuntimeError):
    def __init__(self, phase, summary, observation, checkpoint):
        super().__init__(f"Native guest connection timed out during {phase}")
        self.phase = phase
        self.summary = summary
        self.observation = observation
        self.checkpoint = checkpoint


def retryable_native_timeout(result):
    events = set(result.get("eventTypes", []))
    checkpoint_status = result.get("checkpointStatus")
    return (
        result.get("result") == "guest_vsock_timeout"
        and result.get("failurePhase") == "vm_startup"
        and result.get("taskPassed") is True
        and checkpoint_status in {"checkpointed", "missing_at_checkpoint"}
        and (checkpoint_status == "checkpointed" or result.get("launchLogProven") is True)
        and result.get("timelineStatus") == "available"
        and result.get("appAlive") is True
        and "guest_vsock_timeout" in events
        and result.get("nativeTimelineComplete") is True
        and retryable_native_event_sequence(result.get("nativeEvents"))
    )


def retryable_native_event_sequence(events):
    if not isinstance(events, list) or not events:
        return False
    complete, sanitized_events = bounded_native_event_sequence(
        {"status": "available", "truncated": False, "events": events}
    )
    if not complete or sanitized_events != events:
        return False
    names = [event.get("event") for event in events if isinstance(event, dict)]
    if len(names) != len(events):
        return False
    if names.count("vm_start_beginning") != 1 or names.count("guest_vsock_timeout") != 1:
        return False
    start = names.index("vm_start_beginning")
    timeout = names.index("guest_vsock_timeout")
    if start > timeout:
        return False
    if {"startup_complete", "shutdown_started", "already_connected"} & set(names):
        return False
    if {"startup_failed", "auto_reinstall"} & set(names[:timeout]):
        return False
    return names[timeout + 1 :] in (
        [],
        ["startup_failed"],
        ["startup_failed", "auto_reinstall"],
    )


def bounded_native_event_sequence(timeline):
    if not isinstance(timeline, dict) or timeline.get("status") != "available":
        return False, []
    raw_events = timeline.get("events")
    if not isinstance(raw_events, list) or len(raw_events) > VM_LOG_EVENT_LIMIT:
        return False, []
    events = []
    previous_at = None
    for item in raw_events:
        if not isinstance(item, dict) or set(item) != {"at", "event"}:
            return False, events
        at = item.get("at")
        event = item.get("event")
        if (
            not isinstance(at, str)
            or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", at) is None
            or not isinstance(event, str)
            or event not in VM_EVENT_TYPES
            or (previous_at is not None and at < previous_at)
        ):
            return False, events
        events.append({"at": at, "event": event})
        previous_at = at
    return timeline.get("truncated") is False, events


def startup_attempt_evidence(result):
    result_code = result.get("result")
    if result_code not in {
        "passed",
        "guest_vsock_timeout",
        "startup_evidence_failure",
        "preflight_failure",
        "attempt_error",
    }:
        result_code = "attempt_error"
    failure_phase = result.get("failurePhase")
    if failure_phase not in {None, "startup_probe", "vm_startup"}:
        failure_phase = "unknown"
    checkpoint_status = result.get("checkpointStatus")
    if checkpoint_status not in {
        None,
        "checkpointed",
        "missing_at_checkpoint",
        "unreadable_at_checkpoint",
        "too_large_at_checkpoint",
    }:
        checkpoint_status = "unknown"
    timeline_status = result.get("timelineStatus")
    if timeline_status not in {
        None,
        "available",
        "missing",
        "unreadable",
        "rotated",
        "too_large",
        "not_checkpointed",
        "missing_at_checkpoint",
        "unreadable_at_checkpoint",
        "too_large_at_checkpoint",
    }:
        timeline_status = "unknown"
    evidence = {
        "result": result_code,
        "passed": result.get("passed") is True,
        "taskPassed": result.get("taskPassed") is True,
        "failurePhase": failure_phase,
        "checkpointStatus": checkpoint_status,
        "timelineStatus": timeline_status,
        "launchLogProven": result.get("launchLogProven") is True,
        "eventTypes": sorted(
            event
            for event in result.get("eventTypes", [])
            if isinstance(event, str) and event in VM_EVENT_TYPES
        ),
        "appAlive": result.get("appAlive") is True,
    }
    timeline_complete, native_events = bounded_native_event_sequence(result.get("timeline"))
    evidence["nativeTimelineComplete"] = timeline_complete
    evidence["nativeEvents"] = native_events
    if proof := bounded_vm_log_proof(result.get("launchLogProof")):
        evidence["launchLogProof"] = proof
    return evidence


def bounded_vm_log_proof(proof):
    if not isinstance(proof, dict):
        return None

    def integer(value):
        return value if type(value) is int and 0 <= value <= VM_LOG_PROOF_MAX_INTEGER else None

    def clock(snapshot):
        if not isinstance(snapshot, dict):
            return None
        return {
            name: integer(snapshot.get(name))
            for name in ("wallBeforeNs", "wallAfterNs", "monotonicNs")
        }

    status = proof.get("status")
    reason = proof.get("reason")
    absence_reason = proof.get("checkpointAbsenceReason")
    if not isinstance(status, str) or status not in {"proven", "rejected"}:
        return None
    return {
        "status": status,
        "reason": reason
        if isinstance(reason, str) and reason in VM_LOG_PROOF_REASONS
        else "unknown",
        "checkpointAbsenceReason": (
            absence_reason
            if isinstance(absence_reason, str) and absence_reason in VM_LOG_PROOF_ABSENCE_REASONS
            else "unknown"
        ),
        "checkpointClock": clock(proof.get("checkpointClock")),
        "observationClock": clock(proof.get("observationClock")),
        "checkedAtNs": integer(proof.get("checkedAtNs")),
        "birthtimeNs": integer(proof.get("birthtimeNs")),
        "expectedParentDevice": integer(proof.get("expectedParentDevice")),
        "expectedParentInode": integer(proof.get("expectedParentInode")),
        "observedParentDevice": integer(proof.get("observedParentDevice")),
        "observedParentInode": integer(proof.get("observedParentInode")),
        "parentIsDirectory": proof.get("parentIsDirectory")
        if type(proof.get("parentIsDirectory")) is bool
        else None,
        "openedFileDevice": integer(proof.get("openedFileDevice")),
        "openedFileInode": integer(proof.get("openedFileInode")),
        "openedFileIsRegular": proof.get("openedFileIsRegular")
        if type(proof.get("openedFileIsRegular")) is bool
        else None,
        "pathFileDevice": integer(proof.get("pathFileDevice")),
        "pathFileInode": integer(proof.get("pathFileInode")),
        "pathFileIsRegular": proof.get("pathFileIsRegular")
        if type(proof.get("pathFileIsRegular")) is bool
        else None,
        "proven": proof.get("proven") is True,
    }


def startup_probe_failure_evidence(error):
    failure_stage = getattr(error, "stage", "unknown")
    if failure_stage not in {"model", "response", "no-tools", "ui-newtask"}:
        failure_stage = "unknown"
    cause = getattr(error, "cause", error)
    exception_type = type(cause).__name__
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", exception_type):
        exception_type = "Exception"
    detail = redact(str(cause))
    try:
        startup_task = json.loads((EVIDENCE / "startup-probe-task.json").read_text())
    except (OSError, ValueError, TypeError):
        startup_task = {}
    prompt = startup_task.get("prompt") if isinstance(startup_task, dict) else None
    if isinstance(prompt, str) and prompt:
        detail = detail.replace(prompt, "[STARTUP PROMPT]")
    return {
        "stage": "startup_probe",
        "failureStage": failure_stage,
        "exceptionType": exception_type,
        "detail": " ".join(detail.split())[:512],
    }


def run_startup_recovery(attempt, cleanup, evidence_root):
    """Run at most six readiness attempts, requiring cleanup before each restart."""
    evidence_root.mkdir(parents=True, exist_ok=True)
    outcomes = []
    cleanup_result = None
    for number in range(1, MAX_STARTUP_ATTEMPTS + 1):
        directory = evidence_root / f"attempt-{number}"
        directory.mkdir(parents=True, exist_ok=True)
        try:
            raw_result = attempt(number, directory)
        except Exception:
            raw_result = {"result": "attempt_error", "passed": False}
        result = startup_attempt_evidence(raw_result)
        outcomes.append(result)
        (directory / "result.json").write_text(json.dumps(result, indent=2))
        if result["passed"]:
            break
        if number == MAX_STARTUP_ATTEMPTS or not retryable_native_timeout(result):
            break
        try:
            raw_cleanup = cleanup(raw_result, directory)
        except Exception:
            raw_cleanup = {"passed": False, "result": "cleanup_error"}
        if not isinstance(raw_cleanup, dict):
            raw_cleanup = {}
        cleanup_name = raw_cleanup.get("result")
        cleanup_event_types = raw_cleanup.get("eventTypes", [])
        if not isinstance(cleanup_event_types, list):
            cleanup_event_types = []
        cleanup_timeline_complete, cleanup_native_events = bounded_native_event_sequence(
            raw_cleanup.get("timeline")
        )
        cleanup_result = {
            "passed": raw_cleanup.get("passed") is True,
            "result": cleanup_name
            if isinstance(cleanup_name, str)
            and cleanup_name
            in {
                "confirmed",
                "vm_cleanup_unconfirmed",
                "app_not_running",
                "stop_or_reap_failed",
                "cleanup_error",
            }
            else "cleanup_error",
            "eventTypes": sorted(
                event
                for event in cleanup_event_types
                if isinstance(event, str) and event in VM_EVENT_TYPES
            ),
            "nativeTimelineComplete": cleanup_timeline_complete,
            "nativeEvents": cleanup_native_events,
        }
        (directory / "cleanup.json").write_text(json.dumps(cleanup_result, indent=2))
        if not cleanup_result["passed"]:
            break

    summary = {
        "attemptCount": len(outcomes),
        "firstAttemptPassed": outcomes[0]["passed"],
        "recovered": len(outcomes) > 1 and outcomes[-1]["passed"],
        "lastResult": (
            outcomes[-1]["result"]
            if cleanup_result is None or cleanup_result["passed"]
            else "cleanup_failure"
        ),
        "attempts": outcomes,
    }
    if cleanup_result is not None:
        summary["cleanup"] = cleanup_result
    (evidence_root / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def startup_marker_record(journey_id, summary):
    if journey_id not in {"inference-file", "skill-routing-on", "routing-off"}:
        return None
    if not isinstance(summary, dict):
        return None
    attempts = summary.get("attempts")
    count = summary.get("attemptCount")
    if (
        not isinstance(attempts, list)
        or type(count) is not int
        or not 1 <= count <= MAX_STARTUP_ATTEMPTS
    ):
        return None
    if len(attempts) != count or summary.get("lastResult") not in {
        "passed",
        "guest_vsock_timeout",
        "startup_evidence_failure",
        "preflight_failure",
        "attempt_error",
        "cleanup_failure",
    }:
        return None
    first_result = attempts[0].get("result") if isinstance(attempts[0], dict) else None
    first_passed = first_result == "passed"
    first_launch_log_proven = (
        isinstance(attempts[0], dict) and attempts[0].get("launchLogProven") is True
    )
    first_reason = (
        None
        if first_passed
        else "native_vm_connection_timeout"
        if first_result == "guest_vsock_timeout" and first_launch_log_proven
        else "other"
    )
    final_passed = summary["lastResult"] == "passed"
    record = {
        "schemaVersion": STARTUP_RECORD_SCHEMA_VERSION,
        "journeyId": journey_id,
        "firstStartupOutcome": "success" if first_passed else "failure",
        "firstFailureReason": first_reason,
        "finalStartupOutcome": "success" if final_passed else "failure",
        "startupAttemptCount": count,
        "recovered": (
            count > 1
            and not first_passed
            and first_reason == "native_vm_connection_timeout"
            and final_passed
        ),
        "complete": True,
    }
    return record


def persist_startup_marker(record):
    path = BASE_EVIDENCE / "startup-recovery.json"
    if path.exists():
        existing = json.loads(path.read_text())
        if (
            not isinstance(existing, dict)
            or existing.get("schemaVersion") != 1
            or not isinstance(existing.get("journeys"), list)
        ):
            raise RuntimeError("Existing startup-recovery.json has an unsupported format")
        journeys = existing["journeys"]
    else:
        journeys = []
    if record not in journeys:
        journeys.append(record)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({"schemaVersion": 1, "journeys": journeys}, indent=2))
    temporary.replace(path)


def emit_startup_recovery_marker(journey_id, summary):
    record = startup_marker_record(journey_id, summary)
    if record is None:
        return
    persist_startup_marker(record)
    print(
        "UG_COWORK_STARTUP_RECOVERY " + json.dumps(record, separators=(",", ":")),
        flush=True,
    )


def read_phase_result(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def wait_for_vm_startup(log, checkpoint, app, report, phase, timeout=VM_STARTUP_TIMEOUT_SECONDS):
    """Require full VM startup evidence from the current Desktop launch."""
    started = time.monotonic()
    deadline = started + timeout
    observation = {"passed": False}
    phases = report.setdefault("vmStartupPhases", {})
    phases[phase] = observation
    while True:
        summary = vm_event_summary(log, checkpoint)
        observation.update(
            at=datetime.now(UTC).isoformat(),
            elapsedSeconds=round(time.monotonic() - started, 1),
            timeline=summary,
            appExitCode=app.poll(),
        )
        events = set(summary.get("eventTypes", []))
        launch_log_proven = summary.get("launchLogProven") is True
        observation["launchLogProven"] = launch_log_proven
        observation["startupState"] = (
            "ready"
            if "startup_complete" in events and launch_log_proven
            else "starting"
            if events & {"vm_start_beginning", "download_and_sdk_prepare_started"}
            else "not_observed"
        )
        save("vm-startup.json", json.dumps(phases, indent=2))
        if "guest_vsock_timeout" in events:
            if launch_log_proven:
                raise NativeGuestStartupTimeout(phase, summary, observation, checkpoint)
            raise RuntimeError(
                f"VM timeout event could not be attributed to the current launch during {phase}; "
                "see vm-startup.json"
            )
        if events & {"startup_failed", "auto_reinstall", "shutdown_started"}:
            raise RuntimeError(f"VM startup failed during {phase}; see vm-startup.json")
        if observation["appExitCode"] is not None:
            raise RuntimeError(f"Desktop exited before {phase}")
        if summary["status"] not in {"available", "missing"}:
            raise RuntimeError(
                f"VM startup evidence is incomplete during {phase}; see vm-startup.json"
            )
        if "startup_complete" in events and launch_log_proven:
            observation["passed"] = True
            save("vm-startup.json", json.dumps(phases, indent=2))
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"VM startup did not complete during {phase} within {timeout}s; see vm-startup.json"
            )
        time.sleep(1)


def vm_startup_cleanup_error(summary):
    if summary["status"] != "available":
        return "Full VM startup timeline was incomplete through Desktop shutdown"
    events = summary["eventTypes"]
    failures = {"guest_vsock_timeout", "startup_failed", "auto_reinstall"}
    if failures & set(events):
        return "VM startup failed before Desktop shutdown"
    try:
        startup = events.index("startup_complete")
        shutdown = events.index("shutdown_started")
    except ValueError:
        return "Full VM startup and intentional shutdown were not both recorded"
    if startup > shutdown:
        return "Full VM startup was not recorded before intentional shutdown"
    return None


def vm_retry_cleanup_confirmed(before, after):
    if before.get("launchLogProven") is not True or after.get("launchLogProven") is not True:
        return False
    before_complete, before_events = bounded_native_event_sequence(before)
    after_complete, after_events = bounded_native_event_sequence(after)
    if (
        not before_complete
        or not after_complete
        or not retryable_native_event_sequence(before_events)
    ):
        return False
    if after_events[: len(before_events)] != before_events:
        return False
    names = [event["event"] for event in after_events]
    timeout = names.index("guest_vsock_timeout")
    return names[timeout + 1 :] in (
        ["shutdown_started"],
        ["startup_failed", "shutdown_started"],
        ["startup_failed", "auto_reinstall", "shutdown_started"],
    )


# Probe-wide, so a restart that starts between two waits still extends the next one.
handled_vm_restarts = vm_restarts()


def wait_for(label, timeout=60, require_all=False, enabled=False, role=None):
    global handled_vm_restarts
    started = time.monotonic()
    deadline = started + timeout
    next_log = started + 30
    condition = {
        "labels": sorted(label) if not isinstance(label, str) else label,
        "requireAll": require_all,
        "enabled": enabled,
    }
    if role is not None:
        condition["role"] = role
    last = ""
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            last = ui("snapshot", timeout=min(45, remaining))
            if matches_labels(last, label, require_all=require_all, enabled=enabled, role=role):
                return last
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            last = str(exc)
        count = vm_restarts()
        restarted = count > handled_vm_restarts
        # A rotated log lowers the count; rebase so the next marker still registers.
        handled_vm_restarts = count
        if restarted:
            grace = VM_RESTART_GRACE_SECONDS
            # One grace period per wait, even if Desktop keeps failing VM startup.
            extended = min(time.monotonic() + grace, started + timeout + grace)
            if extended > deadline:
                deadline = extended
                print(
                    "Cowork wait extended: Desktop is relaunching after a VM startup failure",
                    flush=True,
                )
        if time.monotonic() >= next_log:
            record_wait(condition, started, last)
            next_log = time.monotonic() + 30
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    record_wait(condition, started, last)
    save("last-ui.json", last)
    raise RuntimeError(f"Timed out waiting for {label}")


def open_cowork():
    navigation_labels = ("Cowork", "Scheduled")
    navigation = wait_for((*navigation_labels, "Show sidebar"), enabled=True)
    if not matches_labels(navigation, navigation_labels, enabled=True):
        try:
            ui("click", "Show sidebar", wait_until_enabled=False)
        except RuntimeError as exc:
            if str(exc) != "Control unavailable: Show sidebar":
                raise
        navigation = wait_for(navigation_labels, enabled=True)
    save("navigation-ui.json", navigation)
    if matches_labels(navigation, "Cowork", enabled=True):
        ui("click", "Cowork")
    wait_for(NEW_TASK_PAGE, role="AXWebArea")
    return wait_for(("Scheduled", "Write your prompt to Claude", "Start task"), require_all=True)


def select_model(snapshot, label):
    """Select the target model in Cowork, returning the picker label Desktop opened with."""
    selected_labels = {f"Model: {label}{suffix}" for suffix in MODEL_LABEL_SUFFIXES}
    initial = first_label_with_prefix(snapshot, "Model: ")
    if initial is None:
        raise RuntimeError("Cowork did not show a model picker")
    # Desktop starts on its own default model, which is not the target for every provider service.
    if initial not in selected_labels:
        ui("click", initial)
        ui("click", wait_for_model_option(label))
        wait_for(selected_labels)
    return initial


def wait_for_model_option(label, timeout=60):
    deadline = time.monotonic() + timeout
    snapshot = ""
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            snapshot = ui("snapshot", timeout=min(45, remaining))
            if option := model_option_label(snapshot, label):
                return option
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            snapshot = str(exc)
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    save("last-ui.json", snapshot)
    raise RuntimeError(f"Timed out waiting for model option {label}")


def wait_for_followup_prompt(*, task_page=None):
    label = "Write your prompt to Claude"
    deadline = time.monotonic() + 60
    busy_started = None
    busy_elapsed = 0.0
    busy_snapshot = last = ""
    next_busy_log = 0.0
    while True:
        now = time.monotonic()
        remaining = (
            EXIT_BUSY_TIMEOUT_SECONDS - busy_elapsed - (now - busy_started)
            if busy_started is not None
            else deadline - now
        )
        if remaining <= 0:
            if busy_started is not None:
                save("last-ui.json", busy_snapshot)
                print(
                    f"Cowork exit-busy state timed out after {EXIT_BUSY_TIMEOUT_SECONDS}s",
                    flush=True,
                )
                raise RuntimeError(
                    f"Cowork exit-busy state did not clear within {EXIT_BUSY_TIMEOUT_SECONDS} seconds"
                )
            break
        try:
            last = ui("snapshot", timeout=min(45, remaining))
            busy = any(
                len(row) == 7
                and (
                    row[0] == "AXBusyIndicator"
                    or any(
                        marker in field.casefold()
                        for field in row[1:5]
                        for marker in ("cleanly exit", "finishing up")
                    )
                )
                for row in json.loads(last)
            )
            now = time.monotonic()
            if (
                busy_started is not None
                and busy_elapsed + now - busy_started >= EXIT_BUSY_TIMEOUT_SECONDS
            ):
                continue
            if busy:
                if busy_started is None:
                    busy_started = now
                    next_busy_log = now
                busy_snapshot = last
            elif busy_started is not None:
                elapsed = now - busy_started
                busy_elapsed += elapsed
                deadline += elapsed
                busy_started = None
                print(f"Cowork exit-busy state cleared after {busy_elapsed:.1f}s", flush=True)
            if (
                busy_started is None
                and matches_labels(last, label, enabled=True)
                and (task_page is None or matches_labels(last, task_page, role="AXWebArea"))
            ):
                return last
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            last = str(exc)
            if (
                busy_started is not None or busy_elapsed
            ) and last == "Claude process is unavailable":
                save("last-ui.json", busy_snapshot)
                elapsed = busy_elapsed + (
                    time.monotonic() - busy_started if busy_started is not None else 0
                )
                print(
                    f"Cowork exit-busy state failed after {elapsed:.1f}s: Claude process unavailable",
                    flush=True,
                )
                raise RuntimeError(
                    "Claude process is unavailable after Cowork exit-busy state"
                ) from exc
        now = time.monotonic()
        if busy_started is not None and now >= next_busy_log:
            print(
                f"Cowork exit-busy state active for {busy_elapsed + now - busy_started:.1f}s",
                flush=True,
            )
            next_busy_log = now + 30
        remaining = (
            EXIT_BUSY_TIMEOUT_SECONDS - busy_elapsed - (now - busy_started)
            if busy_started is not None
            else deadline - now
        )
        time.sleep(min(2, max(0, remaining)))
    save("last-ui.json", last)
    raise RuntimeError(f"Timed out waiting for {label}")


def check_model_source(profile):
    if profile["inferenceProvider"] != "gateway":
        raise RuntimeError("Expected gateway inference")
    headers = profile.get("inferenceCustomHeaders", {})
    configured_provider = headers.get("Databricks-Model-Provider-Service") or ""
    if configured_provider != PROVIDER:
        raise RuntimeError(
            f"Desktop routes to model provider service {configured_provider!r}, expected {PROVIDER!r}"
        )
    if not PROVIDER and headers.get("Databricks-Model-Service-Parent-Schema") not in (
        None,
        "",
        "system.ai",
    ):
        raise RuntimeError("Expected system.ai schema")
    helper_args = profile.get("inferenceCredentialHelperArgs", [])
    if ("--relay" in helper_args) != RELAY:
        raise RuntimeError(f"Desktop credential helper relay mode should be {RELAY}")
    if ("--claude-binary" in helper_args) != RELAY:
        raise RuntimeError(f"Desktop credential helper Claude CLI binary should be {RELAY}")


def configured_model_label(profile):
    models = profile["inferenceModels"]
    target_id = MODEL if PROVIDER else desktop_model_id(MODEL)
    targets = [model for model in models if model["name"] == target_id]
    if len(targets) != 1:
        raise RuntimeError(f"Expected model missing or ambiguous: {MODEL}")
    label = targets[0].get("labelOverride") or target_id
    matching_labels = [
        model for model in models if (model.get("labelOverride") or model["name"]) == label
    ]
    if len(matching_labels) != 1:
        raise RuntimeError("Configured target model label is ambiguous")
    return label


def configure():
    workspace = os.environ.get("UCODE_TEST_WORKSPACE", "")
    if not workspace or not os.environ.get("DATABRICKS_BEARER"):
        raise RuntimeError("Existing CI workspace and bearer are required")
    if RELAY and not (PROVIDER and os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()):
        raise RuntimeError("A relay test requires a provider service and CLAUDE_CODE_OAUTH_TOKEN")
    config = Path.home() / ".databrickscfg"
    # Desktop gives connectors a near-empty environment, so MCP lanes use a PAT profile on disk.
    if MCP_SERVICE:
        minted = process.run(
            [
                sys.executable,
                str(Path(__file__).parents[1] / "desktop-pat.py"),
                "create",
                "--config",
                str(config),
                "--state",
                str(TEMP / "cowork-pat-id"),
            ],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        if minted.returncode or not minted.stdout.strip():
            save("desktop-pat-stderr.txt", minted.stderr)
            raise RuntimeError("Could not mint the Desktop PAT: " + redact(minted.stderr)[-500:])
        os.environ["UG_COWORK_PAT"] = minted.stdout.strip()
    else:
        config.write_text(f"[desktop-ci]\nhost = {workspace}\nauth_type = databricks-cli\n")
        config.chmod(0o600)
    result = process.run(
        [
            str(Path(sys.executable).parent / "ug"),
            "configure",
            "--profile",
            "desktop-ci",
            "--agents",
            "claude",
            "--disable-databricks-ai-tools",
            "--skip-upgrade",
            *(["--provider", PROVIDER] if PROVIDER else []),
            *(["--mcp", MCP_SERVICE] if MCP_SERVICE else []),
            *(["--use-pat"] if MCP_SERVICE else []),
        ],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=180,
    )
    save("configure.txt", result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError("UG configure failed; see configure.txt")
    profile = json.loads((Path.home() / DESKTOP_PROFILE).read_text())
    check_model_source(profile)
    label = configured_model_label(profile)
    save(
        "configuration.json",
        json.dumps(
            {
                "provider": "gateway",
                "modelProvider": PROVIDER,
                "relay": RELAY,
                "model": MODEL,
                "label": label,
            }
        ),
    )
    return label


def stop_probe(signum, _frame):
    raise ProbeStopped(f"Cowork probe stopped by {signal.Signals(signum).name}")


def stop_app(app):
    app.terminate()
    try:
        app.wait(timeout=10)
    except subprocess.TimeoutExpired:
        app.kill()
        app.wait(timeout=10)
    return app.poll()


def stop_desktop_processes():
    pattern = r"^/Applications/Claude[.]app/Contents/"
    for sig in ("TERM", "KILL"):
        result = process.run(
            ["/usr/bin/pkill", f"-{sig}", "-f", pattern], capture_output=True, timeout=10
        )
        if result.returncode not in (0, 1):
            raise RuntimeError("Could not stop Claude Desktop processes")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = process.run(["/usr/bin/pgrep", "-f", pattern], capture_output=True, timeout=10)
            if result.returncode == 1:
                return
            if result.returncode != 0:
                raise RuntimeError("Could not inspect Claude Desktop processes")
            time.sleep(0.2)
    raise RuntimeError("Claude Desktop processes did not exit")


def main(
    private,
    capability="inference",
    shared_app=None,
    mcp_state=None,
    vm_state=None,
    *,
    keep_app=False,
    prepared_task=None,
    model_configuration=None,
):
    global EVIDENCE
    if sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Use a disposable macOS GitHub Actions runner")
    baseline_evidence = EVIDENCE
    if capability != "inference":
        EVIDENCE = baseline_evidence / capability
    phase_evidence = EVIDENCE
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    report = {
        "model": model_configuration["model"] if model_configuration else MODEL,
        "modelProvider": PROVIDER,
        "relay": RELAY,
        "responseAsserted": False,
        "taskPassed": False,
    }
    routing_bootstrap = os.environ.get(ROUTING_BOOTSTRAP_ENV) == "true" and (
        (capability == "inference" and (shared_app is None or vm_state is not None))
        or (capability == "file" and vm_state is not None)
        or capability == "skill"
    )
    startup_gate_required = (
        routing_bootstrap
        or capability in {"skill", "routing-on", "routing-off"}
        or (capability in {"inference", "file"} and vm_state is not None)
    )
    startup_gate_passed = False
    retain_app = shared_app is not None and (capability == "inference" or keep_app)
    verify_vm_shutdown = routing_bootstrap or (capability == "routing-on" and vm_state is not None)
    app = shared_app[0] if shared_app else None
    task = None
    policy_backup = TEMP / "cowork-desktop-policy.backup"
    profile_path = Path.home() / DESKTOP_PROFILE
    policy_script = Path(__file__).parents[1] / "desktop-policy.py"
    shared_log = shared_app[1] if shared_app and len(shared_app) > 1 else {}
    raw_log = Path(shared_log.get("logPath", private / "native.log"))
    native_log_offset = shared_log.get(
        "logOffset",
        int((private / "native-offset.txt").read_text()) if app is not None else 0,
    )
    vm_log = Path.home() / VM_LOG
    vm_checkpoint = vm_state.get("checkpoint") if vm_state is not None else None
    handlers = {sig: signal.signal(sig, stop_probe) for sig in (signal.SIGTERM, signal.SIGALRM)}
    signal.alarm(PROBE_TIMEOUT_SECONDS)
    phase = "setup"

    def save_native_log_phase():
        if raw_log.parent != private or raw_log.name not in NATIVE_LOG_BASENAMES:
            raise RuntimeError("Active native log is outside the private probe directory")
        (private / "native-log-path.txt").write_text(raw_log.name)
        (private / "native-offset.txt").write_text(str(native_log_offset))

    def save_native_log_capture(raw_data):
        if native_log_offset < 0 or native_log_offset > len(raw_data):
            raise ValueError("Invalid native log phase offset")
        captured_log = EVIDENCE / "native.log"
        capture = {
            "schemaVersion": 1,
            "logName": raw_log.name,
            "offset": native_log_offset,
            "sourceSize": len(raw_data),
            "evidenceSha256": hashlib.sha256(captured_log.read_bytes()).hexdigest(),
        }
        temporary = private / "native-log-capture.json.tmp"
        temporary.write_text(json.dumps(capture))
        temporary.replace(private / "native-log-capture.json")

    def launch_native_app(attempt_number):
        nonlocal app, raw_log, native_log_offset, vm_checkpoint
        if startup_gate_required:
            vm_checkpoint = vm_log_checkpoint_for_launch(vm_log)
            if vm_state is not None:
                vm_state["checkpoint"] = vm_checkpoint
        else:
            prepare_vm_log_parent(vm_log)
        raw_log = private / native_log_basename(attempt_number)
        native_log_offset = 0
        with os.fdopen(os.open(raw_log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as log:
            save_native_log_phase()
            app = process.popen(
                [
                    "/Applications/Claude.app/Contents/MacOS/Claude",
                    "--force-renderer-accessibility",
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )

    def copy_phase_evidence(destination, recovery_root):
        destination.mkdir(parents=True, exist_ok=True)
        for source in phase_evidence.iterdir():
            if source == recovery_root:
                continue
            target = destination / source.name
            if source.is_dir():
                shutil.copytree(source, target, dirs_exist_ok=True)
            else:
                shutil.copy2(source, target)

    def capture_attempt_log(destination):
        if raw_log.exists():
            save(
                "native.log",
                raw_log.read_bytes()[native_log_offset:].decode("utf-8", errors="replace"),
                directory=destination,
            )

    def run_startup_gate(preflight, gate_phase):
        global EVIDENCE
        nonlocal app, raw_log, native_log_offset, vm_checkpoint, startup_gate_passed
        import tasks

        recovery_root = phase_evidence / "startup-recovery-attempts"
        expected_model = (
            task.get("parentModel")
            if task and task.get("capability") == "routing"
            else (task or {}).get("expectedModel")
            or (model_configuration or {}).get("model")
            or MODEL
        )
        if task and task.get("capability") == "routing":
            candidates = task.get("candidates", [])
        else:
            try:
                candidates = [
                    entry["name"]
                    for entry in json.loads(profile_path.read_text())["inferenceModels"]
                ]
            except (OSError, ValueError, KeyError, TypeError):
                candidates = []

        def attempt(number, directory):
            nonlocal app, raw_log, native_log_offset, vm_checkpoint, startup_gate_passed
            global EVIDENCE
            if number == 1:
                copy_phase_evidence(directory, recovery_root)
            EVIDENCE = directory
            startup_gate_passed = False
            task_passed = False
            try:
                if number > 1:
                    launch_native_app(number)
                if number > 1 or not preflight:
                    try:
                        snapshot = tasks.new_task(sys.modules[__name__])
                    except Exception as exc:
                        raise tasks.StartupProbeFailure("ui-newtask", exc) from exc
                    save("startup-probe-cowork-ui.json", snapshot)
                    try:
                        initial_model = select_model(snapshot, model_label)
                    except Exception as exc:
                        raise tasks.StartupProbeFailure("model", exc) from exc
                    save(
                        "startup-probe-model-selection.json",
                        json.dumps({"expectedLabel": model_label, "initialLabel": initial_model}),
                    )
                tasks.run_startup_probe(sys.modules[__name__], expected_model, candidates)
                task_passed = True
            except Exception as exc:
                startup_failure = startup_probe_failure_evidence(exc)
                save("startup-probe-failure.json", json.dumps(startup_failure))
                capture_attempt_log(directory)
                return {
                    "result": "preflight_failure",
                    "passed": False,
                    "taskPassed": task_passed,
                    "failurePhase": "startup_probe",
                    "failureStage": startup_failure["failureStage"],
                    "checkpointStatus": (vm_checkpoint or {}).get("status"),
                    "timelineStatus": None,
                    "eventTypes": [],
                    "appAlive": app is not None and app.poll() is None,
                }
            try:
                wait_for_vm_startup(vm_log, vm_checkpoint, app, report, gate_phase)
            except NativeGuestStartupTimeout as exc:
                capture_attempt_log(directory)
                return {
                    "result": "guest_vsock_timeout",
                    "passed": False,
                    "taskPassed": task_passed,
                    "failurePhase": "vm_startup",
                    "checkpointStatus": (exc.checkpoint or {}).get("status"),
                    "timelineStatus": exc.summary.get("status"),
                    "launchLogProven": exc.summary.get("launchLogProven") is True,
                    "launchLogProof": exc.summary.get("launchLogProof"),
                    "eventTypes": exc.summary.get("eventTypes", []),
                    "appAlive": app is not None and app.poll() is None,
                    "timeline": exc.summary,
                }
            except (OSError, RuntimeError, subprocess.SubprocessError):
                capture_attempt_log(directory)
                timeline = vm_event_summary(vm_log, vm_checkpoint)
                return {
                    "result": "startup_evidence_failure",
                    "passed": False,
                    "taskPassed": task_passed,
                    "failurePhase": "vm_startup",
                    "checkpointStatus": (vm_checkpoint or {}).get("status"),
                    "timelineStatus": timeline.get("status"),
                    "launchLogProven": timeline.get("launchLogProven") is True,
                    "launchLogProof": timeline.get("launchLogProof"),
                    "eventTypes": timeline.get("eventTypes", []),
                    "appAlive": app is not None and app.poll() is None,
                    "timeline": timeline,
                }
            capture_attempt_log(directory)
            startup_gate_passed = True
            if vm_state is not None:
                vm_state["ready"] = True
            vm_phases = report.get("vmStartupPhases")
            gate_observation = vm_phases.get(gate_phase) if isinstance(vm_phases, dict) else None
            current_timeline = (
                gate_observation.get("timeline", {}) if isinstance(gate_observation, dict) else {}
            )
            if not isinstance(current_timeline, dict):
                current_timeline = {}
            return {
                "result": "passed",
                "passed": True,
                "taskPassed": task_passed,
                "failurePhase": None,
                "checkpointStatus": (vm_checkpoint or {}).get("status"),
                "timelineStatus": current_timeline.get("status"),
                "launchLogProven": current_timeline.get("launchLogProven") is True,
                "launchLogProof": current_timeline.get("launchLogProof"),
                "eventTypes": current_timeline.get("eventTypes", []),
                "appAlive": app is not None and app.poll() is None,
                "timeline": current_timeline,
            }

        def cleanup_failed_startup(result, directory):
            nonlocal app
            if app is None or app.poll() is not None:
                return {"passed": False, "result": "app_not_running"}
            try:
                if stop_app(app) is None:
                    return {"passed": False, "result": "stop_or_reap_failed"}
                stop_desktop_processes()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                return {"passed": False, "result": "stop_or_reap_failed"}
            app = None
            deadline = time.monotonic() + 15
            after = vm_event_summary(vm_log, vm_checkpoint)
            while time.monotonic() < deadline and not vm_retry_cleanup_confirmed(
                result.get("timeline", {}), after
            ):
                time.sleep(0.5)
                after = vm_event_summary(vm_log, vm_checkpoint)
            confirmed = vm_retry_cleanup_confirmed(result.get("timeline", {}), after)
            save("vm-cleanup-after-timeout.json", json.dumps(after, indent=2), directory=directory)
            return {
                "passed": confirmed,
                "result": "confirmed" if confirmed else "vm_cleanup_unconfirmed",
                "eventTypes": after.get("eventTypes", []),
                "timeline": after,
            }

        try:
            summary = run_startup_recovery(attempt, cleanup_failed_startup, recovery_root)
        finally:
            EVIDENCE = phase_evidence
        report["startupRecovery"] = summary
        report.update(
            attemptCount=summary["attemptCount"],
            firstAttemptPassed=summary["firstAttemptPassed"],
            recovered=summary["recovered"],
            lastResult=summary["lastResult"],
        )
        save("startup-recovery-summary.json", json.dumps(summary, indent=2))
        if summary["lastResult"] != "passed":
            if summary["lastResult"] == "cleanup_failure":
                report["cleanupError"] = "Could not confirm failed-startup VM cleanup"
                report["failurePhase"] = "cleanup"
            else:
                report["failurePhase"] = "vm_startup"
            raise RuntimeError("Native VM startup gate failed; see startup-recovery-summary.json")

    try:
        if capability == "inference":
            model_label = configure()
            print("UG gateway profile configured", flush=True)
            if mcp_state is not None:
                import tasks

                process.run(
                    [
                        sys.executable,
                        str(policy_script),
                        "apply",
                        str(profile_path),
                        str(policy_backup),
                    ],
                    check=True,
                )
                desktop_log = Path.home() / "Library/Logs/Claude-3p/main.log"
                mcp_state["checkpoint"] = tasks.log_checkpoint(desktop_log)
        else:
            import tasks

            model_label = json.loads((baseline_evidence / "configuration.json").read_text())[
                "label"
            ]
            if model_configuration is not None:
                model_label = model_configuration["label"]
            elif capability.startswith("routing-"):
                model_label = configured_model_label(json.loads(profile_path.read_text()))
            if capability == "mcp" and mcp_state is None:
                process.run(
                    [
                        sys.executable,
                        str(policy_script),
                        "apply",
                        str(profile_path),
                        str(policy_backup),
                    ],
                    check=True,
                )
            task = prepared_task or tasks.prepare_task(capability, sys.modules[__name__])
            if model_configuration is not None:
                task["expectedModel"] = model_configuration["model"]
            save("task.json", json.dumps(task, indent=2))
            report.update(capability=capability, passed=False, submitted=False)
        if capability == "mcp":
            desktop_log = Path.home() / "Library/Logs/Claude-3p/main.log"
            log_offset, log_prefix = (
                mcp_state["checkpoint"]
                if mcp_state is not None
                else tasks.log_checkpoint(desktop_log)
            )
        if app is None:
            phase = "launch"
            launch_native_app(1)
        phase = "ui"
        if capability == "inference":
            snapshot = wait_for(("Get started", "Continue"), timeout=60)
            save("initial-ui.json", snapshot)
            if matches_labels(snapshot, "Get started"):
                ui("click", "Get started")
            wait_for("Continue")
            ui("click", "Continue")
            print("Gateway onboarding accepted", flush=True)
            snapshot = open_cowork()
        else:
            if capability == "mcp":
                deadline = time.monotonic() + 300
                tasks.wait_for_connector(desktop_log, log_offset, log_prefix, deadline)
            snapshot = tasks.new_task(sys.modules[__name__])
        report["coworkActivated"] = True
        print("Cowork task screen ready", flush=True)
        save("cowork-ui.json", snapshot)
        report["initialModel"] = select_model(snapshot, model_label)
        print("Cowork model selected", flush=True)
        if task and startup_gate_required and not (vm_state is not None and vm_state.get("ready")):
            phase = "vm_startup"
            run_startup_gate(True, "startup-before-task")
        phase = "inference"
        if task:
            tasks.run_task(
                sys.modules[__name__], task, report, deadline if capability == "mcp" else None
            )
            report["taskPassed"] = report.get("responseAsserted") is True
            if capability in {"routing-on", "routing-off"}:
                if not report.get("responseAsserted"):
                    raise RuntimeError("Routing task did not succeed before VM startup check")
                phase = "vm_startup"
                wait_for_vm_startup(
                    vm_log, vm_checkpoint, app, report, "startup-after-routing-task"
                )
            if capability == "file" and startup_gate_required:
                if not report.get("responseAsserted"):
                    raise RuntimeError("Task did not succeed before VM startup check")
                phase = "vm_startup"
                wait_for_vm_startup(vm_log, vm_checkpoint, app, report, "startup-before-stop")
                startup_gate_passed = True
            if capability == "routing-on":
                phase = "session_controls"
                tasks.run_session_toggles(sys.modules[__name__], task, report)
        else:
            wait_for(NEW_TASK_PAGE, role="AXWebArea")
            ui("type", "Write your prompt to Claude", PROMPT)
            ui("click", "Start task")
            print("Start task requested", flush=True)
            snapshot = wait_for(
                ("Claude responded: 48213", "Claude finished the response"),
                timeout=240,
                require_all=True,
            )
            save("response-ui.json", snapshot)
            report.update(responseAsserted=True, responseFinished=True, expectedResponse="48213")
            report["taskPassed"] = True
            if startup_gate_required:
                phase = "vm_startup"
                run_startup_gate(False, "startup-before-stop")
    except Exception as exc:
        report["error"] = str(exc)
        report["failurePhase"] = phase
        report["responseAsserted"] = False
        print("Cowork probe error: " + redact(str(exc)), flush=True)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            if app:
                try:
                    save("final-ui.json", ui("snapshot"))
                except Exception as exc:
                    report["captureError"] = str(exc)
                try:
                    process.run(
                        ["/usr/sbin/screencapture", "-x", str(EVIDENCE / "desktop.png")], timeout=15
                    )
                except Exception as exc:
                    report["screenshotError"] = str(exc)
                if verify_vm_shutdown and (startup_gate_passed or capability == "routing-on"):
                    try:
                        wait_for_vm_startup(
                            vm_log,
                            vm_checkpoint,
                            app,
                            report,
                            "startup-before-stop-recheck",
                            timeout=0,
                        )
                    except (OSError, RuntimeError) as exc:
                        report["vmStartupRecheckError"] = str(exc)
                        report.setdefault("failurePhase", "vm_startup")
                        report["responseAsserted"] = False
                if retain_app and report["responseAsserted"]:
                    shared_state = {"logPath": str(raw_log), "logOffset": native_log_offset}
                    if shared_app:
                        shared_app[:] = [app, shared_state]
                    else:
                        shared_app.extend((app, shared_state))
                else:
                    try:
                        report["exitCode"] = stop_app(app)
                        if policy_backup.exists():
                            stop_desktop_processes()
                    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                        report["cleanupError"] = str(exc)
                        report.setdefault("failurePhase", "cleanup")
                        report["responseAsserted"] = False
                    if shared_app:
                        shared_app.clear()
                if verify_vm_shutdown and not (retain_app and report["responseAsserted"]):
                    summary = vm_event_summary(vm_log, vm_checkpoint)
                    report["vmStartupAfterCleanup"] = summary
                    try:
                        save("vm-startup-after-cleanup.json", json.dumps(summary, indent=2))
                    except OSError as exc:
                        report["vmStartupEvidenceError"] = str(exc)
                        report.setdefault("failurePhase", "evidence")
                        report["responseAsserted"] = False
                    if error := vm_startup_cleanup_error(summary):
                        report["vmStartupCleanupError"] = error
                        report.setdefault("failurePhase", "cleanup")
                        report["responseAsserted"] = False
            try:
                if raw_log.exists():
                    raw_data = raw_log.read_bytes()
                    if native_log_offset < 0 or native_log_offset > len(raw_data):
                        raise ValueError("Invalid native log phase offset")
                    save(
                        "native.log",
                        raw_data[native_log_offset:].decode("utf-8", errors="replace"),
                    )
                    if not shared_app:
                        save_native_log_capture(raw_data)
                        raw_log.unlink()
            except (OSError, ValueError) as exc:
                report["logError"] = str(exc)
                report.setdefault("failurePhase", "evidence")
                report["responseAsserted"] = False
            if retain_app and shared_app and not report["responseAsserted"]:
                try:
                    report["exitCode"] = stop_app(shared_app[0])
                    if policy_backup.exists():
                        stop_desktop_processes()
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    report["cleanupError"] = str(exc)
                    report.setdefault("failurePhase", "cleanup")
                shared_app.clear()
            if policy_backup.exists() and "cleanupError" in report:
                report["policyRestoreError"] = "Desktop may still be running; backup retained"
            elif policy_backup.exists() and not (
                retain_app and shared_app and report["responseAsserted"]
            ):
                try:
                    process.run(
                        [
                            sys.executable,
                            str(policy_script),
                            "restore",
                            str(profile_path),
                            str(policy_backup),
                        ],
                        check=True,
                    )
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    report["policyRestoreError"] = str(exc)
                    report.setdefault("failurePhase", "cleanup")
                    report["responseAsserted"] = False
            if task:
                report["passed"] = report["responseAsserted"]
                try:
                    tasks.capture_sessions(sys.modules[__name__], task)
                except OSError as exc:
                    report["sessionCaptureError"] = str(exc)
            save("result.json", json.dumps(report, indent=2))
            if retain_app and shared_app and report["responseAsserted"]:
                native_log_offset = raw_log.stat().st_size
                save_native_log_phase()
                shared_app[1].update(logPath=str(raw_log), logOffset=native_log_offset)
            if report["responseAsserted"]:
                message = (
                    f"Cowork {capability} passed"
                    if shared_app is not None
                    else "Cowork inference passed"
                )
            else:
                message = "Cowork probe failed; see evidence"
            print(message, flush=True)
        finally:
            EVIDENCE = baseline_evidence
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
    return 0 if report["responseAsserted"] else 1


def run_inference_task(private, capability):
    shared_app = []
    mcp_state = {} if capability == "mcp" else None
    vm_state = {} if capability == "file" else None
    try:
        result = main(private, "inference", shared_app, mcp_state, vm_state)
        inference_report = read_phase_result(BASE_EVIDENCE / "result.json")
        if result:
            summary = inference_report.get("startupRecovery")
            emit_startup_recovery_marker("inference-file", summary)
            return result
        main(private, capability, shared_app, mcp_state, vm_state)
        report = read_phase_result(BASE_EVIDENCE / capability / "result.json")
        # The capability result is asserted separately; unsafe teardown must block later checks.
        failed = int(
            any(key in report for key in ("cleanupError", "logError", "policyRestoreError"))
            or (vm_state is not None and not report.get("responseAsserted"))
        )
        summary = inference_report.get("startupRecovery")
        emit_startup_recovery_marker("inference-file", summary)
        return failed
    finally:
        cleanup_shared_app(shared_app)


def run_skill_routing_task(private):
    import tasks

    shared_app = []
    vm_state = {}
    try:
        routing_evidence = BASE_EVIDENCE / "routing-on"
        routing_evidence.mkdir(parents=True, exist_ok=True)
        preparation = SimpleNamespace(
            MODEL=MODEL,
            DESKTOP_PROFILE=DESKTOP_PROFILE,
            save=partial(save, directory=routing_evidence),
        )
        try:
            baseline_model = json.loads((BASE_EVIDENCE / "configuration.json").read_text())
            routing_task = tasks.prepare_task("routing-on", preparation)
        except Exception as exc:
            for capability in ("routing-on", "skill"):
                directory = BASE_EVIDENCE / capability
                directory.mkdir(parents=True, exist_ok=True)
                save(
                    "result.json",
                    json.dumps(
                        {
                            "capability": capability,
                            "passed": False,
                            "taskPassed": False,
                            "submitted": False,
                            "responseAsserted": False,
                            "failurePhase": "setup",
                            "error": str(exc)
                            if capability == "routing-on"
                            else "Routing preparation failed; skill not run",
                        }
                    ),
                    directory=directory,
                )
            return 1
        result = main(
            private,
            "skill",
            shared_app,
            vm_state=vm_state,
            keep_app=True,
            model_configuration=baseline_model,
        )
        if result:
            skill_report = read_phase_result(BASE_EVIDENCE / "skill/result.json")
            summary = skill_report.get("startupRecovery")
            emit_startup_recovery_marker("skill-routing-on", summary)
            return result
        result = main(
            private, "routing-on", shared_app, vm_state=vm_state, prepared_task=routing_task
        )
        skill_report = read_phase_result(BASE_EVIDENCE / "skill/result.json")
        summary = skill_report.get("startupRecovery")
        emit_startup_recovery_marker("skill-routing-on", summary)
        return result
    finally:
        cleanup_shared_app(shared_app)


def cleanup_shared_app(shared_app):
    if not shared_app:
        return
    pending = sys.exception()
    errors = []
    try:
        stop_app(shared_app[0])
    except (OSError, subprocess.TimeoutExpired) as exc:
        errors.append(str(exc))
    backup = TEMP / "cowork-desktop-policy.backup"
    if backup.exists() and not errors:
        try:
            stop_desktop_processes()
            process.run(
                [
                    sys.executable,
                    str(Path(__file__).parents[1] / "desktop-policy.py"),
                    "restore",
                    str(Path.home() / DESKTOP_PROFILE),
                    str(backup),
                ],
                check=True,
            )
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            errors.append(str(exc))
    if errors:
        message = redact("Cowork cleanup failed: " + "; ".join(errors))
        if pending is None:
            raise RuntimeError(message)
        print(message, file=sys.stderr, flush=True)


if __name__ == "__main__":
    private = Path(sys.argv[1])
    capability = sys.argv[2] if len(sys.argv) > 2 else "inference"
    if capability in {"inference-file", "inference-mcp"}:
        result = run_inference_task(private, capability.removeprefix("inference-"))
    elif capability == "skill-routing-on":
        result = run_skill_routing_task(private)
    else:
        result = main(private, capability)
        if capability == "routing-off":
            report = read_phase_result(BASE_EVIDENCE / capability / "result.json")
            summary = report.get("startupRecovery")
            emit_startup_recovery_marker("routing-off", summary)
    sys.exit(result)
