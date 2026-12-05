"""Retain bounded process-state evidence for Pi launch timeouts."""

import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os


def _validated(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def _case_id(env):
    try:
        tags = json.loads(env.get("AI_GATEWAY_REQUEST_TAGS", "{}"))
    except (TypeError, ValueError):
        return None
    return _validated(tags.get("ug_ci_case"), r"[0-9a-f]{24}") if isinstance(tags, dict) else None


def _snapshot(started, process):
    try:
        return (
            datetime.now(UTC).isoformat(),
            round(time.monotonic() - started, 3),
            process.poll(),
            True,
        )
    except Exception:
        return None, None, None, False


def _record(
    env, event, started, family, model, process=None, stdout=None, stderr=None, snapshot=None
):
    try:
        if env.get("GITHUB_ACTIONS") != "true" or not env.get("RUNNER_TEMP"):
            return
        run_id = _validated(env.get("GITHUB_RUN_ID"), r"[0-9]{1,20}")
        attempt = _validated(env.get("GITHUB_RUN_ATTEMPT"), r"[0-9]{1,10}")
        server = _validated(env.get("GITHUB_SERVER_URL"), r"https://[A-Za-z0-9.-]{1,253}")
        repo = _validated(
            env.get("GITHUB_REPOSITORY"), r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}"
        )
        run_url = f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else None
        if run_url and attempt:
            run_url += f"/attempts/{attempt}"
        at, elapsed, status, known = (
            snapshot
            if snapshot is not None
            else _snapshot(started, process)
            if process is not None
            else (datetime.now(UTC).isoformat(), round(time.monotonic() - started, 3), None, False)
        )
        row = {
            "event": event,
            "test": "tests/test_e2e.py::TestPiLaunch::test_launch_pi_per_model",
            "at": at,
            "elapsed_seconds": elapsed,
            "case_id": _case_id(env),
            "family": _validated(family, r"(?:gemini|codex|oss|claude-[a-z]{1,15})"),
            "model": _validated(model, r"(?:system\.ai\.|databricks-)[a-zA-Z0-9._-]{1,100}"),
            "pid": process.pid if process else None,
            "process_alive": status is None if process is not None and known else None,
            "exit_code": status,
            "stdout_bytes": len(stdout.encode("utf-8"))
            if isinstance(stdout, str)
            else len(stdout)
            if isinstance(stdout, bytes)
            else None,
            "stderr_bytes": len(stderr.encode("utf-8"))
            if isinstance(stderr, str)
            else len(stderr)
            if isinstance(stderr, bytes)
            else None,
            "run_id": run_id,
            "run_attempt": attempt,
            "job": "e2e-shards" if env.get("GITHUB_JOB") == "e2e-shards" else None,
            "github_sha": _validated(env.get("GITHUB_SHA"), r"[0-9a-fA-F]{40}"),
            "run_url": run_url,
            "job_url": None,
            "pi_version": _validated(
                env.get("UG_CI_PI_VERSION"),
                r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}(?:[-+][A-Za-z0-9.-]{1,50})?",
            ),
            "python_version": ".".join(str(part) for part in sys.version_info[:3]),
            "node_version": None,
            "session_id": None,
            "request_id": None,
            "trace_id": None,
            "dispatch": None,
            "first_response": None,
        }
        with (Path(env["RUNNER_TEMP"]) / "pi-launch-diagnostics.jsonl").open(
            "a", encoding="utf-8"
        ) as output:
            output.write(json.dumps(row) + "\n")
    except Exception:
        # Capture must not alter the test's outcome.
        pass


def run_pi(command, env, timeout, family, model):
    started = time.monotonic()
    try:
        process = subprocess_cross_os.popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        _record(env, "spawn_error", started, family, model)
        raise
    with process:
        spawned = _snapshot(started, process)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            timed_out = _snapshot(started, process)
            process.kill()
            _record(env, "spawn", started, family, model, process, snapshot=spawned)
            _record(
                env,
                "timeout",
                started,
                family,
                model,
                process,
                error.stdout,
                error.stderr,
                snapshot=timed_out,
            )
            if os.name == "nt":
                error.stdout, error.stderr = process.communicate()
            else:
                process.wait()
            _record(env, "exit", started, family, model, process)
            raise
        except BaseException:
            process.kill()
            _record(env, "spawn", started, family, model, process, snapshot=spawned)
            _record(env, "error", started, family, model, process)
            raise
        status = process.poll()
        _record(env, "spawn", started, family, model, process, snapshot=spawned)
        _record(env, "exit", started, family, model, process, stdout, stderr)
    return subprocess.CompletedProcess(process.args, status, stdout, stderr)
