"""Observe MCP reply timing without retaining request or response payloads."""

import errno
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os


def _record(env, event, started, process=None, request_id=None):
    try:
        if env.get("GITHUB_ACTIONS") != "true" or not env.get("RUNNER_TEMP"):
            return
        path = Path(env["RUNNER_TEMP"]) / "web-search-mcp-phases.jsonl"
        if path.exists() and path.stat().st_size >= 65_536:
            return

        def valid(key, pattern):
            value = env.get(key, "")
            return value if re.fullmatch(pattern, value) else None

        run_id = valid("GITHUB_RUN_ID", r"[0-9]{1,20}")
        attempt = valid("GITHUB_RUN_ATTEMPT", r"[0-9]{1,10}")
        server = valid("GITHUB_SERVER_URL", r"https://[A-Za-z0-9.-]{1,253}")
        repo = valid("GITHUB_REPOSITORY", r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
        run_url = f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else None
        status = process.poll() if process is not None else None
        row = {
            "event": event,
            "at": datetime.now(UTC).isoformat(),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "test": "tests/test_e2e.py::TestWebSearchMcpSubprocess::test_subprocess_initialize_list_and_call",
            "pid": process.pid if process is not None else None,
            "process_alive": status is None if process is not None else None,
            "exit_code": status,
            "mcp_request_id": request_id,
            "model": valid(
                "UCODE_WEB_SEARCH_MODEL", r"(?:system\.ai\.|databricks-)[A-Za-z0-9._-]{1,120}"
            ),
            "run_id": run_id,
            "run_attempt": attempt,
            "run_url": f"{run_url}/attempts/{attempt}" if run_url and attempt else run_url,
            "github_sha": valid("GITHUB_SHA", r"[0-9a-fA-F]{40}"),
            "job": "e2e-shards" if env.get("GITHUB_JOB") == "e2e-shards" else None,
            "python_version": ".".join(str(part) for part in sys.version_info[:3]),
            "job_url": None,
            "session_id": None,
            "gateway_request_id": None,
            "trace_id": None,
        }
        with path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(row) + "\n")
    except (OSError, ValueError, TypeError):
        pass  # Diagnostic capture must not replace the original test outcome.


def run_mcp(command, *, input, env, timeout):
    """Run the legacy Gateway web-search case with its scoped phase metadata."""
    started = time.monotonic()
    _record(env, "start", started)
    with tempfile.TemporaryFile() as errors:
        try:
            process = subprocess_cross_os.popen(
                command,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
            )
        except OSError:
            _record(env, "spawn_error", started)
            raise
        _record(env, "spawn", started, process)
        lines = []

        def read_replies():
            seen = set()
            for line in process.stdout:
                lines.append(line)
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                request_id = reply.get("id") if isinstance(reply, dict) else None
                if type(request_id) is int and request_id in (1, 2, 3) and request_id not in seen:
                    seen.add(request_id)
                    phase = {1: "initialize", 2: "tools_list", 3: "tools_call"}[request_id]
                    _record(env, phase, started, process, request_id)

        reader = threading.Thread(target=read_replies, daemon=True)
        reader.start()
        try:
            try:
                try:
                    process.stdin.write(input)
                finally:
                    process.stdin.close()
            except OSError as error:
                # Preserve the child's exit status and stderr when it stops reading early.
                if error.errno not in (errno.EPIPE, errno.EINVAL):
                    raise
                _record(env, "stdin_closed_early", started, process)
            process.wait(timeout=max(0, timeout - (time.monotonic() - started)))
            # The child met its deadline; observer drain must not create a model timeout.
            reader.join(timeout=max(5, timeout - (time.monotonic() - started)))
            if reader.is_alive():
                raise RuntimeError("MCP stdout did not close after the child exited")
        except BaseException as error:
            _record(
                env,
                "timeout" if isinstance(error, subprocess.TimeoutExpired) else "error",
                started,
                process,
            )
            if process.poll() is None:
                process.kill()
            process.wait()
            reader.join(timeout=5)
            if isinstance(error, subprocess.TimeoutExpired):
                errors.seek(0)
                error.stdout = "".join(lines)
                error.stderr = errors.read().decode("utf-8", errors="replace")
            raise
        finally:
            _record(env, "exit", started, process)
            if not reader.is_alive():
                process.stdout.close()
            if not process.stdin.closed:
                process.stdin.close()
        errors.seek(0)
        return subprocess.CompletedProcess(
            process.args,
            process.returncode,
            "".join(lines),
            errors.read().decode("utf-8", errors="replace"),
        )
