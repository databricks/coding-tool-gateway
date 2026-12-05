"""Observe web-search MCP phases without putting persistence on the process I/O path."""

import errno
import json
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os

_PERSIST_LOCK = threading.Lock()


def _persist(env, events):
    if not _PERSIST_LOCK.acquire(blocking=False):
        return
    try:
        if env.get("GITHUB_ACTIONS") != "true" or not env.get("RUNNER_TEMP"):
            return

        def valid(key, pattern):
            value = env.get(key, "")
            return value if re.fullmatch(pattern, value) else None

        run_id = valid("GITHUB_RUN_ID", r"[0-9]{1,20}")
        attempt = valid("GITHUB_RUN_ATTEMPT", r"[0-9]{1,10}")
        server = valid("GITHUB_SERVER_URL", r"https://[A-Za-z0-9.-]{1,253}")
        repo = valid("GITHUB_REPOSITORY", r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
        run_url = f"{server}/{repo}/actions/runs/{run_id}" if server and repo and run_id else None
        case = valid(
            "PYTEST_CURRENT_TEST",
            r"tests/[A-Za-z0-9_./]+\.py::[A-Za-z0-9_:]+ \((?:setup|call|teardown)\)",
        )
        metadata = {
            "test": case.rsplit(" ", 1)[0] if case else None,
            "model": valid(
                "UCODE_WEB_SEARCH_MODEL", r"(?:system\.ai\.|databricks-)[A-Za-z0-9._-]{1,120}"
            ),
            "run_id": run_id,
            "run_attempt": attempt,
            "run_url": f"{run_url}/attempts/{attempt}" if run_url and attempt else run_url,
            "github_sha": valid("GITHUB_SHA", r"[0-9a-fA-F]{40}"),
            "job": valid("GITHUB_JOB", r"[A-Za-z0-9_-]{1,100}"),
            "python_version": ".".join(str(part) for part in sys.version_info[:3]),
            "job_url": None,
            "session_id": None,
            "gateway_request_id": None,
            "trace_id": None,
        }
        data = "".join(json.dumps({**metadata, **event}) + "\n" for event in events)
        path = Path(env["RUNNER_TEMP"]) / "web-search-mcp-phases.jsonl"
        size = path.stat().st_size if path.exists() else 0
        if size + len(data.encode("utf-8")) <= 65_536:
            with path.open("a", encoding="utf-8") as output:
                output.write(data)
    except Exception:
        pass  # Capture must not replace the original test outcome.
    finally:
        _PERSIST_LOCK.release()


def _publish(env, events):
    def write():
        try:
            _persist(env, events)
        except Exception:
            pass

    try:
        env = dict(env)
        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        writer.join(timeout=0.1)
    except Exception:
        pass


def run_web_search_mcp(command, *, input, env, timeout):
    started = time.monotonic()
    process = None
    events, io_errors = [], []
    stdout, stderr = [], []
    workers = []

    def observe(event, request_id=None):
        try:
            status = process.poll() if process is not None else None
            events.append(
                {
                    "event": event,
                    "at": datetime.now(UTC).isoformat(),
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "pid": process.pid if process is not None else None,
                    "process_alive": status is None if process is not None else None,
                    "exit_code": status,
                    "mcp_request_id": request_id,
                }
            )
        except Exception:
            pass

    def transfer(action, pipe):
        try:
            with pipe:
                action(pipe)
        except OSError as error:
            if pipe is process.stdin and error.errno in (errno.EPIPE, errno.EINVAL):
                observe("stdin_closed_early")
            else:
                io_errors.append(error)
        except Exception as error:
            io_errors.append(error)

    def read_replies(pipe):
        seen = set()
        for line in pipe:
            stdout.append(line)
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            request_id = reply.get("id") if isinstance(reply, dict) else None
            if type(request_id) is int and request_id in (1, 2, 3) and request_id not in seen:
                seen.add(request_id)
                observe({1: "initialize", 2: "tools_list", 3: "tools_call"}[request_id], request_id)

    observe("start")
    try:
        try:
            process = subprocess_cross_os.popen(
                command,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError:
            observe("spawn_error")
            raise
        observe("spawn")
        actions = (
            (lambda pipe: pipe.write(input), process.stdin),
            (read_replies, process.stdout),
            (lambda pipe: stderr.append(pipe.read()), process.stderr),
        )
        try:
            for action, pipe in actions:
                worker = threading.Thread(target=transfer, args=(action, pipe), daemon=True)
                worker.start()
                workers.append(worker)
            # Input writes and both output streams must not hold the caller past the deadline.
            process.wait(timeout=max(0, timeout - (time.monotonic() - started)))
            for worker in workers:
                worker.join(timeout=max(5, timeout - (time.monotonic() - started)))
            if any(worker.is_alive() for worker in workers):
                raise RuntimeError("MCP stdio did not close after the child exited")
            if io_errors:
                raise io_errors[0]
        except BaseException as error:
            observe("timeout" if isinstance(error, subprocess.TimeoutExpired) else "error")
            if process.poll() is None:
                process.kill()
            process.wait()
            for worker in workers:
                worker.join(timeout=5)
            if isinstance(error, subprocess.TimeoutExpired):
                error.stdout, error.stderr = "".join(stdout), "".join(stderr)
            raise
        finally:
            observe("exit")
            for _, pipe in actions[len(workers) :]:
                pipe.close()
        return subprocess.CompletedProcess(
            process.args, process.returncode, "".join(stdout), "".join(stderr)
        )
    finally:
        # Only bounded metadata crosses this boundary; a stalled sink cannot block stdio.
        _publish(env, sorted(events, key=lambda event: event["elapsed_seconds"]))
