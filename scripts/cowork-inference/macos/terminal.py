import argparse
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from diagnostics import process_group_members, redact
from guest_boot import GuestBootObserver

from ucode.os_compatibility import subprocess_cross_os as process

PROBE_TIMEOUT_SECONDS = 900
PROBE_CLEANUP_SECONDS = 90
REQUIRED_PROBE_ENVIRONMENT = (
    "UCODE_TEST_WORKSPACE",
    "DATABRICKS_BEARER",
    "RUNNER_TEMP",
    "GITHUB_ACTIONS",
    "PATH",
)
OPTIONAL_PROBE_ENVIRONMENT = (
    "UG_COWORK_PROVIDER",
    "UG_COWORK_MODEL",
    "UG_COWORK_VERIFY_MODEL",
    "UG_COWORK_RELAY",
    "UG_COWORK_MCP",
    "UG_COWORK_ROUTING_BOOTSTRAP",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "GITHUB_RUN_ID",
    "GITHUB_RUN_ATTEMPT",
    "GITHUB_JOB",
    "GITHUB_SHA",
    "GITHUB_SERVER_URL",
    "GITHUB_REPOSITORY",
)
TERMINAL_TIMEOUT_SECONDS = PROBE_TIMEOUT_SECONDS + PROBE_CLEANUP_SECONDS + 30
STARTUP_MARKER_PREFIX = "UG_COWORK_STARTUP_RECOVERY "
STARTUP_OUTCOMES = {"success", "failure", "unknown"}


def terminal_outcome_path(capability):
    evidence = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence"
    return evidence / f"terminal-outcome-{capability}.json"


def write_terminal_outcome(capability, *, passed, complete):
    path = terminal_outcome_path(capability)
    result = json.dumps(
        {
            "schemaVersion": 1,
            "capability": capability,
            "passed": passed,
            "complete": complete,
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(result + "\n")
    temporary.replace(path)


def is_safe_startup_marker(line):
    if not line.startswith(STARTUP_MARKER_PREFIX) or len(line) > 2048:
        return False
    try:
        marker = json.loads(line.removeprefix(STARTUP_MARKER_PREFIX))
    except (ValueError, RecursionError):
        return False
    required = {
        "schemaVersion",
        "journeyId",
        "firstStartupOutcome",
        "firstFailureReason",
        "finalStartupOutcome",
        "startupAttemptCount",
        "recovered",
        "complete",
    }
    if not isinstance(marker, dict) or set(marker) != required:
        return False
    return (
        type(marker["schemaVersion"]) is int
        and marker["schemaVersion"] == 1
        and isinstance(marker["journeyId"], str)
        and marker["journeyId"] in {"inference-file", "skill-routing-on", "routing-off"}
        and isinstance(marker["firstStartupOutcome"], str)
        and marker["firstStartupOutcome"] in STARTUP_OUTCOMES
        and (marker["firstFailureReason"] is None or isinstance(marker["firstFailureReason"], str))
        and marker["firstFailureReason"] in {None, "native_vm_connection_timeout", "other"}
        and isinstance(marker["finalStartupOutcome"], str)
        and marker["finalStartupOutcome"] in STARTUP_OUTCOMES
        and type(marker["startupAttemptCount"]) is int
        and marker["startupAttemptCount"] in {1, 2}
        and type(marker["recovered"]) is bool
        and type(marker["complete"]) is bool
        and marker["recovered"]
        is (
            marker["startupAttemptCount"] == 2
            and marker["firstStartupOutcome"] == "failure"
            and marker["firstFailureReason"] == "native_vm_connection_timeout"
            and marker["finalStartupOutcome"] == "success"
        )
        and (marker["firstStartupOutcome"] != "success" or marker["firstFailureReason"] is None)
        and (marker["firstStartupOutcome"] != "failure" or marker["firstFailureReason"] is not None)
    )


def stop_process_group(private):
    pid_file = private / "pid.txt"
    if not pid_file.exists():
        return
    group = int(pid_file.read_text())
    if group <= 1 or group == os.getpgrp():
        raise RuntimeError("Refusing to terminate the runner process group")
    status = private / "status.txt"
    if not status.exists():
        try:
            os.kill(group, signal.SIGTERM)
            deadline = time.monotonic() + PROBE_CLEANUP_SECONDS
            while time.monotonic() < deadline and not status.exists():
                os.kill(group, 0)
                time.sleep(0.1)
        except ProcessLookupError:
            pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(group, sig)
        except ProcessLookupError:
            return
        except PermissionError as exc:
            try:
                snapshot = process.run(
                    ["/bin/ps", "-axo", "pgid=,stat="],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                )
                if not snapshot.stdout.strip():
                    raise ValueError("ps returned no processes")
                live = any(
                    int(pgid) == group and not state.startswith("Z")
                    for pgid, state in (line.split() for line in snapshot.stdout.splitlines())
                )
            except (OSError, ValueError, subprocess.SubprocessError) as inspection:
                raise RuntimeError(
                    f"Cannot inspect probe process group {group} after {sig.name} denied: {inspection}"
                ) from exc
            if live:
                raise RuntimeError(
                    f"{sig.name} denied for live probe process group {group}: {exc}"
                ) from exc
            # Zombies cannot execute or spawn; no live members remain in this group.
            return
        if sig == signal.SIGTERM:
            time.sleep(2)


def unique_json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate native log capture field")
        value[key] = item
    return value


def native_log_capture(private, evidence, log_name, offset):
    capture_path = private / "native-log-capture.json"
    if not capture_path.exists():
        return False
    try:
        capture = json.loads(capture_path.read_text(), object_pairs_hook=unique_json_object)
        if (
            not isinstance(capture, dict)
            or set(capture)
            != {"schemaVersion", "logName", "offset", "sourceSize", "evidenceSha256"}
            or type(capture["schemaVersion"]) is not int
            or capture["schemaVersion"] != 1
            or capture["logName"] != log_name
            or type(capture["offset"]) is not int
            or capture["offset"] != offset
            or capture["offset"] < 0
            or type(capture["sourceSize"]) is not int
            or capture["sourceSize"] < 0
            or capture["offset"] > capture["sourceSize"]
            or not isinstance(capture["evidenceSha256"], str)
            or len(capture["evidenceSha256"]) != 64
            or any(character not in "0123456789abcdef" for character in capture["evidenceSha256"])
        ):
            raise ValueError
        evidence_log = (evidence / "native.log").read_bytes()
        if hashlib.sha256(evidence_log).hexdigest() != capture["evidenceSha256"]:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError("Invalid native log phase capture") from exc
    return True


def cleanup(private, failure, capability="inference"):
    errors = []
    try:
        stop_process_group(private)
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append(f"Stop probe process group: {exc}")
    evidence = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence"
    if capability != "inference":
        evidence /= capability
    try:
        evidence.mkdir(parents=True, exist_ok=True)
        if errors:
            snapshot = {
                "time_unix": time.time(),
                "runner_uid": os.getuid() if os.name == "posix" else None,
            }
            try:
                group = int((private / "pid.txt").read_text())
                snapshot["probe_pgid"] = group
                processes = process.run(
                    ["/bin/ps", "-axo", "pid=,ppid=,pgid=,uid=,ruid=,stat=,comm="],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=3,
                )
                snapshot.update(process_group_members(processes.stdout, group))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                snapshot["inspection_error"] = type(exc).__name__
            try:
                (evidence / "cleanup-processes.json").write_text(json.dumps(snapshot, indent=2))
            except OSError as exc:
                print(
                    f"Cleanup process snapshot unavailable: {type(exc).__name__}", file=sys.stderr
                )
        for source, destination in (("output.txt", "terminal.txt"), ("native.log", "native.log")):
            try:
                path = private / source
                if source == "native.log":
                    phase_path = private / "native-log-path.txt"
                    if phase_path.exists():
                        phase_log = phase_path.read_text()
                        if phase_log not in {"native.log", "native-attempt-2.log"}:
                            raise ValueError("Invalid native log phase path")
                        path = private / phase_log
                    else:
                        candidates = [
                            private / name
                            for name in ("native.log", "native-attempt-2.log")
                            if (private / name).is_file()
                        ]
                        if len(candidates) > 1:
                            raise ValueError("Native log phase identity is missing")
                        if candidates:
                            path = candidates[0]
                offset = 0
                captured = False
                if source == "native.log":
                    offset_path = private / "native-offset.txt"
                    offset = (
                        int(offset_path.read_text())
                        if capability != "inference" and offset_path.exists()
                        else 0
                    )
                    if (private / "native-log-capture.json").exists():
                        captured = native_log_capture(private, evidence, path.name, offset)
                if path.exists():
                    data = path.read_bytes()
                    if source == "native.log" and (offset < 0 or offset > len(data)):
                        raise ValueError("Invalid native log phase offset")
                    text = data[offset:].decode("utf-8", errors="replace")
                    (evidence / destination).write_text(redact(text))
                elif source == "native.log" and (
                    (private / "native-log-path.txt").exists()
                    or (private / "native-log-capture.json").exists()
                ):
                    if offset < 0:
                        raise ValueError("Invalid native log phase offset")
                    if not captured:
                        raise ValueError("Native log phase file is missing")
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        if failure or errors:
            with (evidence / "terminal.txt").open("a") as log:
                log.write(redact("\n".join(filter(None, [failure, *errors]))))
    except OSError as exc:
        errors.append(str(exc))
    finally:
        try:
            shutil.rmtree(private)
        except OSError as exc:
            errors.append(str(exc))
    for error in errors:
        print(redact(f"Probe cleanup failed: {error}"), file=sys.stderr)
    return errors


def main():
    if sys.platform != "darwin":
        raise SystemExit("Use a disposable macOS GitHub Actions runner")
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", type=Path)
    parser.add_argument(
        "--capability",
        choices=(
            "inference",
            "inference-file",
            "inference-mcp",
            "skill-routing-on",
            "file",
            "skill",
            "mcp",
            "routing-on",
            "routing-off",
        ),
        default="inference",
    )
    args = parser.parse_args()
    if args.child:
        environment = args.child
        os.environ.update(json.loads(environment.read_text()))
        environment.unlink()
        if os.getpgrp() != os.getpid():
            os.setsid()
        (environment.parent / "pid.txt").write_text(str(os.getpid()))
        os.execv(
            sys.executable,
            [
                sys.executable,
                str(Path(__file__).with_name("probe.py")),
                str(environment.parent),
                args.capability,
            ],
        )
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Use a disposable macOS GitHub Actions runner")
    observer = GuestBootObserver(
        Path.home() / "Library/Logs/Claude-3p/coworkd.log",
        Path(os.environ["RUNNER_TEMP"])
        / "macos-cowork-evidence"
        / f"guest-boot-{args.capability}.json",
        args.capability,
    )
    return run_observed(
        args.capability,
        observer,
        lambda capability, lifecycle: run_terminal(
            capability, record_result=False, lifecycle=lifecycle
        ),
    )


def run_observed(capability, observer, run):
    write_terminal_outcome(capability, passed=False, complete=False)
    result = 1
    lifecycle = {}
    failure = None
    observer_error = None
    try:
        observer.start()
        result = run(capability, lifecycle)
    except BaseException as exc:
        failure = exc
    finally:
        try:
            observer.stop()
        except BaseException as exc:
            observer_error = exc
        complete = lifecycle.get("cleanup_complete") is True and observer_error is None
        write_terminal_outcome(
            capability,
            passed=(
                complete
                and result == 0
                and failure is None
                and lifecycle.get("cleanup_passed") is True
            ),
            complete=complete,
        )
    if failure is not None:
        raise failure
    if observer_error is not None:
        raise observer_error
    return result


def run_terminal(capability="inference", *, record_result=True, lifecycle=None):
    private = Path(tempfile.mkdtemp(prefix="macos-probe-", dir=os.environ["RUNNER_TEMP"]))
    environment = private / "environment.json"
    output = private / "output.txt"
    status = private / "status.txt"
    command = private / "probe.command"
    failure = ""
    result = 1
    capability_started = False
    shared_capabilities = {
        "inference-file": ("inference", "file"),
        "inference-mcp": ("inference", "mcp"),
        "skill-routing-on": ("skill", "routing-on"),
    }
    try:
        if record_result:
            write_terminal_outcome(capability, passed=False, complete=False)
        environment.write_text(
            json.dumps(
                {key: os.environ[key] for key in REQUIRED_PROBE_ENVIRONMENT}
                | {key: os.environ[key] for key in OPTIONAL_PROBE_ENVIRONMENT if key in os.environ}
            )
        )
        environment.chmod(0o600)
        invocation = shlex.join(
            [
                sys.executable,
                str(Path(__file__).absolute()),
                "--child",
                str(environment),
                "--capability",
                capability,
            ]
        )
        command.write_text(
            "#!/bin/bash\n"
            "umask 077\n"
            f"{invocation} > {shlex.quote(str(output))} 2>&1\n"
            f"echo $? > {shlex.quote(str(status))}\n"
        )
        command.chmod(0o700)
        process.run(
            ["/usr/bin/open", "-a", "Terminal", str(command)],
            check=True,
            stdin=subprocess.DEVNULL,
            timeout=15,
        )
        deadline = time.monotonic() + TERMINAL_TIMEOUT_SECONDS
        reported = set()
        seen_lines = 0
        stages = {
            "UG gateway profile configured",
            "Gateway onboarding accepted",
            "Cowork task screen ready",
            "Cowork model selected",
            "Start task requested",
            "Cowork inference passed",
            "Cowork file passed",
            "Cowork mcp passed",
            "Cowork skill passed",
            "Cowork routing-on passed",
            "Cowork probe failed; see evidence",
        }
        while time.monotonic() < deadline:
            if output.exists():
                lines = output.read_text(errors="replace").splitlines(keepends=True)
                lines = [line.rstrip("\r\n") for line in lines if line.endswith("\n")]
                for line in lines[seen_lines:]:
                    starts_capability = (
                        capability in shared_capabilities
                        and line == f"Cowork {shared_capabilities[capability][0]} passed"
                        and not capability_started
                    )
                    if starts_capability:
                        capability_started = True
                        deadline = time.monotonic() + TERMINAL_TIMEOUT_SECONDS
                    if (
                        line in stages or line.startswith(("Cowork wait: ", "Cowork probe error: "))
                    ) and line not in reported:
                        print(line, flush=True)
                        reported.add(line)
                    if is_safe_startup_marker(line) and line not in reported:
                        print(line, flush=True)
                        reported.add(line)
                    if starts_capability:
                        reported.clear()
                seen_lines = len(lines)
            if status.exists():
                result = status.read_text().strip()
                if result:
                    result = int(result)
                    break
            time.sleep(2)
        else:
            raise RuntimeError("Terminal probe did not finish within its phase time limits")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        failure = str(exc)
        raise
    finally:
        phase_capability = capability
        if capability in shared_capabilities:
            phase_capability = shared_capabilities[capability][int(capability_started)]
        cleanup_complete = False
        try:
            errors = cleanup(private, failure, phase_capability)
            cleanup_complete = True
        except Exception as exc:
            errors = [type(exc).__name__]
        if lifecycle is not None:
            lifecycle.update(
                cleanup_complete=cleanup_complete,
                cleanup_passed=cleanup_complete and not errors,
            )
        if record_result:
            write_terminal_outcome(
                capability,
                passed=cleanup_complete and result == 0 and not failure and not errors,
                complete=cleanup_complete,
            )
    if errors:
        raise RuntimeError("Terminal probe cleanup failed; see diagnostics")
    return result


if __name__ == "__main__":
    sys.exit(main())
