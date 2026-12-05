"""Wait for the current Desktop launch to connect its managed web-search connector."""

import base64
import hashlib
import runpy
import sys
import time
from pathlib import Path

redact = runpy.run_path(str(Path(__file__).parent / "macos/diagnostics.py"))["redact"]


def log_checkpoint(log):
    try:
        data = log.read_bytes()
    except FileNotFoundError:
        return 0, ""
    return len(data), base64.b64encode(hashlib.sha256(data).digest()).decode()


def log_since_checkpoint(log, offset, prefix_hash):
    try:
        data = log.read_bytes()
    except FileNotFoundError:
        data = b""
    if len(data) < offset or (
        prefix_hash
        and base64.b64encode(hashlib.sha256(data[:offset]).digest()).decode() != prefix_hash
    ):
        offset = 0
    return data[offset:], offset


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
        data, offset = log_since_checkpoint(log, offset, prefix_hash)
        for line in data.decode("utf-8", errors="replace").splitlines():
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
    raise RuntimeError(message)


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
