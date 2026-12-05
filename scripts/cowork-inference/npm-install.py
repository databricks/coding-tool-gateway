"""Retry pinned Cowork CLI installs after a runner DNS outage."""

import re
import subprocess
import sys
import time
from pathlib import Path


def _load_run():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    try:
        from ucode.os_compatibility.subprocess_cross_os import run
    finally:
        sys.path.pop(0)
    return run


run = _load_run()


def install(command):
    for attempt in range(1, 4):
        result = run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, end="", flush=True)
        if result.returncode == 0:
            return 0
        if attempt == 3 or not re.search(
            r"^npm (?:error|ERR!) code ENOTFOUND\s*$", result.stdout, re.MULTILINE
        ):
            return result.returncode
        print(f"npm DNS lookup failed; retrying install ({attempt}/3)", flush=True)
        time.sleep(2 * attempt)


if __name__ == "__main__":
    sys.exit(install(sys.argv[1:]))
