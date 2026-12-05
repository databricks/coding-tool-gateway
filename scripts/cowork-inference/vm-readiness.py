"""Read current-launch Cowork VM readiness from the Desktop log."""

import runpy
from datetime import datetime
from pathlib import Path

connector_readiness = runpy.run_path(str(Path(__file__).with_name("connector-readiness.py")))
log_checkpoint = connector_readiness["log_checkpoint"]
log_since_checkpoint = connector_readiness["log_since_checkpoint"]
VM_RESTART_MARKER = "[VM:start] Auto-reinstalling workspace after startup failure"


def vm_ready(log, offset, prefix_hash, since):
    data, _ = log_since_checkpoint(log, offset, prefix_hash)
    ready = None
    for line in data.decode("utf-8", errors="replace").splitlines():
        try:
            at = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if at <= since:
            continue
        message = line[20:]
        if message.startswith(
            ("[info] [VM:start] Beginning startup", "[info] [VM:shutdown] App quit")
        ):
            ready = None
        elif message.startswith(
            ("[error] [VM:start] Startup failed", f"[info] {VM_RESTART_MARKER}")
        ):
            ready = None
        elif message.startswith("[info] [VM:start] Startup complete"):
            ready = "startup complete"
        elif message.startswith("[info] [startVM] VM already connected"):
            ready = "already connected"
    return ready
