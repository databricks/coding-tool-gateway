"""Observe a real folder dialog without interacting with it."""

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process


def stop_observer(_signal, _frame):
    raise SystemExit("Observer stopped")


def main():
    if sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Use a disposable macOS GitHub Actions runner")
    mode, binary, destination = sys.argv[1:]
    destination = Path(destination)
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    pid_file = destination / "observer.pid"
    if mode == "start":
        preflight = process.run(
            [binary, "--preflight"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        (destination / "gui-before.json").write_text(preflight.stdout)
        (destination / "gui-before.stderr").write_text(preflight.stderr)
        command = destination / "observer.command"
        invocation = [
            sys.executable,
            str(Path(__file__).absolute()),
            "observe",
            binary,
            str(destination),
        ]
        command.write_text(
            "#!/bin/bash\numask 077\n/usr/bin/touch "
            + shlex.quote(str(destination / "shell-started"))
            + "\nGITHUB_ACTIONS=true "
            + shlex.join(invocation)
            + " > "
            + shlex.quote(str(destination / "observer.log"))
            + " 2>&1\n"
        )
        command.chmod(0o700)
        process.run(
            ["/usr/bin/open", "-a", "Terminal", str(command)],
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=15,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if pid_file.exists():
                return
            time.sleep(0.1)
        preflight = process.run(
            [binary, "--preflight"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        (destination / "gui-after-launch-timeout.json").write_text(preflight.stdout)
        (destination / "gui-after-launch-timeout.stderr").write_text(preflight.stderr)
        status = {
            "observedRealFolderDialog": False,
            "phase": "terminal_launch",
            "shellStarted": (destination / "shell-started").exists(),
            "observerStarted": False,
        }
        (destination / "status.json").write_text(json.dumps(status))
        raise RuntimeError("Terminal did not start the readonly observer within 30 seconds")
    if mode == "stop":
        if not pid_file.exists():
            return
        pid = int(pid_file.read_text())
        if pid <= 1 or pid == os.getpid():
            raise ValueError("Invalid observer PID")
        try:
            result = process.run(
                ["/bin/ps", "-p", str(pid), "-o", "command="],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if (
                result.returncode == 0
                and str(Path(__file__).absolute()) in result.stdout
                and " observe " in result.stdout
            ):
                os.kill(pid, signal.SIGTERM)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    os.kill(pid, 0)
                    time.sleep(0.1)
                raise RuntimeError("Observer did not exit after termination")
        except ProcessLookupError:
            pass
        return
    if mode != "observe":
        raise ValueError("Unknown observer mode")
    signal.signal(signal.SIGTERM, stop_observer)
    pid_file.write_text(str(os.getpid()))
    started = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    log = Path.home() / "Library/Logs/Claude-3p/main.log"
    deadline = time.monotonic() + 1200
    status = {"observedRealFolderDialog": False, "reason": "deadline"}
    try:
        while time.monotonic() < deadline:
            try:
                lines = log.read_bytes()[-200_000:].decode(errors="replace").splitlines()
            except OSError:
                lines = []
            opened = next(
                (
                    line[:19]
                    for line in lines
                    if line[:19] >= started and "[file-dialog] browseFolders: opening" in line
                ),
                None,
            )
            if opened:
                status = {"observedRealFolderDialog": True, "openedAt": opened}
                time.sleep(1)
                try:
                    result = process.run(
                        [binary],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=40,
                    )
                    (destination / "modal.json").write_text(result.stdout)
                    (destination / "modal.stderr").write_text(result.stderr)
                    status["returncode"] = result.returncode
                except Exception as exc:
                    status["errorType"] = type(exc).__name__
                    if isinstance(exc, subprocess.TimeoutExpired):
                        for stream, data in (("stdout", exc.stdout), ("stderr", exc.stderr)):
                            text = (
                                data.decode(errors="replace")
                                if isinstance(data, bytes)
                                else data or ""
                            )
                            (destination / f"modal.partial-{stream}").write_text(text)
                return
            time.sleep(0.5)
    finally:
        (destination / "status.json").write_text(json.dumps(status))
        pid_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
