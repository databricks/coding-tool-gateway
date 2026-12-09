"""Retain bounded guest boot milestones before Desktop can remove its VM logs."""

import json
import os
import threading
from datetime import UTC, datetime

# The console can contain task output. Only these fixed boot markers are retained.
MARKERS = {
    "kernel_output": b"[KERNEL]",
    "init_started": b"Run /init as init process",
    "vsock_registered": b"NET: Registered PF_VSOCK protocol family",
    "coworkd_started": b"[coworkd] starting coworkd",
    "kernel_panic": b"Kernel panic",
}
READ_LIMIT = 65_536


class GuestBootObserver:
    def __init__(self, source, destination, capability):
        self.source = source
        self.destination = destination
        self.stop_event = threading.Event()
        self.thread = None
        self.identity = None
        self.offset = 0
        self.carry = b""
        self.events = {}
        self.state = {
            "capability": capability,
            "runId": os.environ.get("GITHUB_RUN_ID"),
            "runAttempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "job": os.environ.get("GITHUB_JOB"),
            "commit": os.environ.get("GITHUB_SHA"),
            "scope": "after_terminal_checkpoint",
            "status": "missing",
            "events": self.events,
        }
        try:
            stat = source.stat()
            self.identity = (stat.st_dev, stat.st_ino)
            self.offset = stat.st_size
            self.state["status"] = "available"
        except FileNotFoundError:
            pass
        except OSError:
            self.state["status"] = "checkpoint_unavailable"

    def save(self):
        try:
            self.destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.destination.with_name(self.destination.name + ".tmp")
            temporary.write_text(json.dumps(self.state, indent=2))
            temporary.replace(self.destination)
        except OSError:
            pass

    def observe(self):
        if self.state["status"] == "checkpoint_unavailable":
            return
        try:
            with self.source.open("rb") as log:
                stat = os.fstat(log.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if identity != self.identity or stat.st_size < self.offset:
                    self.offset = 0
                    self.carry = b""
                    self.identity = identity
                log.seek(self.offset)
                # Drain to the size seen at open so a fast-growing console cannot outrun
                # the sampler before Desktop deletes the log.
                observed_at = datetime.now(UTC).isoformat()
                while self.offset < stat.st_size:
                    data = log.read(READ_LIMIT)
                    if not data:
                        break
                    self.offset += len(data)
                    self.scan(data, observed_at)
                self.state["behind"] = stat.st_size > self.offset
            self.state["status"] = "available"
        except FileNotFoundError:
            self.state["status"] = "missing"
            self.save()
            return
        except OSError:
            self.state["status"] = "unreadable"
            self.save()
            return

        self.state["lastObservedAt"] = observed_at
        self.save()

    def scan(self, data, observed_at):
        text = self.carry + data
        normalized = text.replace(b"[KERNEL]", b"")
        for name, marker in MARKERS.items():
            haystack = text if name == "kernel_output" else normalized
            if marker in haystack and name not in self.events:
                self.events[name] = observed_at
        self.carry = text[-256:]

    def start(self):
        self.save()

        def sample():
            try:
                while not self.stop_event.wait(1):
                    self.observe()
            except Exception:
                self.state["status"] = "observer_failed"
                self.save()

        try:
            self.thread = threading.Thread(target=sample, daemon=True)
            self.thread.start()
        except RuntimeError:
            self.state["status"] = "observer_failed"
            self.save()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
        # A sampler still alive after the join could race a final sample on the shared state.
        if self.thread is None or not self.thread.is_alive():
            try:
                self.observe()
            except Exception:
                self.state["status"] = "observer_failed"
                self.save()
