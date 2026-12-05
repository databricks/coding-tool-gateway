"""Capture bounded process and protocol progress when a web-search exchange times out."""

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path


def _now():
    return datetime.now(UTC).isoformat()


def _record_timeout(pid, timeout_snapshot, events):
    try:
        if os.environ.get("GITHUB_ACTIONS") != "true" or not os.environ.get("RUNNER_TEMP"):
            return

        def safe_env(name, pattern):
            value = os.environ.get(name, "")
            return value if re.fullmatch(pattern, value) else None

        run_id = safe_env("GITHUB_RUN_ID", r"[0-9]{1,20}")
        attempt = safe_env("GITHUB_RUN_ATTEMPT", r"[0-9]{1,10}")
        server = safe_env("GITHUB_SERVER_URL", r"https://[A-Za-z0-9.-]{1,253}")
        repo = safe_env("GITHUB_REPOSITORY", r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
        run_url = f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else None
        if run_url and attempt:
            run_url += f"/attempts/{attempt}"
        test = safe_env(
            "PYTEST_CURRENT_TEST",
            r"tests/test_claude_search_provider\.py::[A-Za-z0-9_\[\]-]{1,200} \(call\)",
        )
        artifact = {
            "test": test,
            "run_url": run_url,
            "job_url": None,
            "run_id": run_id,
            "attempt": attempt,
            "sha": safe_env("GITHUB_SHA", r"[0-9a-fA-F]{40}"),
            "python_version": ".".join(map(str, sys.version_info[:3])),
            "pid": pid,
            "events": events,
            "timeout": timeout_snapshot,
        }
        directory = Path(os.environ["RUNNER_TEMP"]) / "web-search-diagnostics"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{pid}-{uuid.uuid4().hex}.json").write_text(
            json.dumps(artifact), encoding="utf-8"
        )
    except Exception:
        pass  # Diagnostics must not replace the timeout.


def run_exchange(command, *, input, env, timeout):
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    started = time.monotonic()
    events = [{"event": "spawn", "at": _now()}]
    streams = {name: {"lines": [], "eof": False, "error": None} for name in ("stdout", "stderr")}
    responses = set()
    lock = threading.Lock()

    def read_stream(name, stream):
        try:
            for line in stream:
                with lock:
                    streams[name]["lines"].append(line)
                    if name == "stdout":
                        try:
                            response = json.loads(line)
                        except ValueError:
                            continue
                        if (
                            isinstance(response, dict)
                            and response.get("jsonrpc") == "2.0"
                            and ("result" in response or "error" in response)
                            and type(response.get("id")) is int
                        ):
                            response_id = response["id"]
                            if response_id in (1, 2, 3) and response_id not in responses:
                                responses.add(response_id)
                                events.append(
                                    {"event": "response", "id": response_id, "at": _now()}
                                )
            with lock:
                streams[name]["eof"] = True
        except Exception as exc:
            with lock:
                streams[name]["error"] = exc
        finally:
            stream.close()

    threads = [
        threading.Thread(target=read_stream, args=(name, getattr(process, name)), daemon=True)
        for name in streams
    ]
    for thread in threads:
        thread.start()
    try:
        try:
            process.stdin.write(input)
            process.stdin.close()
        except BrokenPipeError:
            events.append({"event": "input_error", "at": _now()})
        else:
            events.append({"event": "input_closed", "at": _now()})
        deadline = started + timeout
        process.wait(timeout=max(0, deadline - time.monotonic()))
        for thread in threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads):
            raise subprocess.TimeoutExpired(command, timeout)
    except subprocess.TimeoutExpired:
        with lock:
            exit_code = process.poll()
            snapshot = {
                "at": _now(),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "process_alive": exit_code is None,
                "exit_code": exit_code,
                "stdout_eof": streams["stdout"]["eof"],
                "stderr_eof": streams["stderr"]["eof"],
                "stdout_line_characters": sum(len(line) for line in streams["stdout"]["lines"]),
                "stderr_line_characters": sum(len(line) for line in streams["stderr"]["lines"]),
                "response_ids": sorted(responses),
                "request_id": None,
                "trace_id": None,
            }
            captured_events = list(events)
        if exit_code is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        process.wait()
        captured_events.append({"event": "reaped", "at": _now(), "exit_code": process.returncode})
        _record_timeout(process.pid, snapshot, captured_events)
        raise subprocess.TimeoutExpired(command, timeout) from None
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.wait()
        raise
    for stream in streams.values():
        if stream["error"] is not None:
            raise stream["error"]
    result = subprocess.CompletedProcess(
        command,
        process.returncode,
        "".join(streams["stdout"]["lines"]),
        "".join(streams["stderr"]["lines"]),
    )
    result.check_returncode()
    return result
