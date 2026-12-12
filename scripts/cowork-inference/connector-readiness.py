"""Wait for the current Desktop launch to connect its managed web-search connector."""

import base64
import hashlib
import json
import runpy
import subprocess
import sys
import time
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process

_diagnostics = runpy.run_path(str(Path(__file__).parent / "macos/diagnostics.py"))
redact = _diagnostics["redact"]


class ConnectorTimeout(RuntimeError):
    pass


def log_checkpoint(log):
    try:
        data = log.read_bytes()
    except FileNotFoundError:
        return 0, ""
    return len(data), base64.b64encode(hashlib.sha256(data).digest()).decode()


def warm_shared_backend(evidence, profile_path, server_name):
    """Warm the shared MCP backend before a Desktop launch can race its cold start.

    A first backend spawn that races the Cowork VM boot parks Desktop's connector
    for the whole probe deadline (see tests/failure_log/2026-12-12-cowork-mcp-
    connector-cold-start.md). Answering one initialize through the profile's own
    connector command leaves the backend running first. Warm-up evidence only: a
    failed warm-up must not fail the launch.
    """
    try:
        check = process.run(
            [
                sys.executable,
                str(Path(__file__).parent / "mcp-connect-check.py"),
                "--profile",
                str(profile_path),
                "--server",
                server_name,
            ],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=150,
        )
        output = redact((check.stdout or "") + (check.stderr or ""))
    except TimeoutError:
        # ProbeStopped means the probe was cancelled; whichever module copy raised it,
        # the warm-up must let the stop through. A child timeout is TimeoutExpired.
        raise
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        output = json.dumps({"warmup": "unavailable", "errorType": type(exc).__name__})
    try:
        (Path(evidence) / "mcp-warmup.json").write_text(output[-20_000:], encoding="utf-8")
    except TimeoutError:
        raise
    except OSError:
        pass  # Evidence-only: a broken evidence dir must not fail the Desktop launch.


def wait_for_connector(log, offset, prefix_hash, deadline):
    # Desktop parks a failed connect and retries it lazily (observed in a passing run:
    # connect failed at 22:07:10, lazy reconnect, connected again at 22:09:01), so a
    # failure line must not end the wait; only the deadline can.
    if not log.exists() and not offset and not prefix_hash:
        # An empty checkpoint means the log was already absent before the launch; Desktop
        # logs startup well before its window opens, so it will never appear at this path.
        raise RuntimeError(
            f"Desktop log not found at {log}; cannot observe the web_search connector"
        )
    last_failure = ""
    while time.monotonic() < deadline:
        try:
            data = log.read_bytes()
        except FileNotFoundError:
            data = b""
        if len(data) < offset or (
            prefix_hash
            and base64.b64encode(hashlib.sha256(data[:offset]).digest()).decode() != prefix_hash
        ):
            offset = 0
        for line in data[offset:].decode("utf-8", errors="replace").splitlines():
            if "[custom3p-mcp]" not in line or "name: 'web_search'" not in line:
                continue
            if "connect failed" in line:
                last_failure = redact(line)
            elif "connected {" in line:
                print(redact(line), flush=True)
                return
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    message = "web_search connector did not connect within the task deadline"
    if last_failure:
        message += "; last connector failure: " + last_failure
    raise ConnectorTimeout(message)


if __name__ == "__main__":
    try:
        wait_for_connector(
            Path(sys.argv[1]),
            int(sys.argv[2]),
            # PowerShell drops empty native arguments, so the CLI maps a '-' sentinel
            # to the empty prefix hash that Get-CoworkLogCheckpoint returns for a
            # missing log.
            "" if sys.argv[3] == "-" else sys.argv[3],
            time.monotonic() + float(sys.argv[4]),
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
