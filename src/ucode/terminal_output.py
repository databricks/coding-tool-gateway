"""Keep launcher status records out of the middle of a relayed terminal stream."""

from __future__ import annotations

import codecs
import threading
from collections.abc import Callable


class TerminalOutput:
    """One relay thread owns writes; workers only enqueue complete status records.

    PTY reads can split UTF-8 characters and terminal escape sequences anywhere.
    Forward the application's bytes unchanged, but remember whether the terminal
    is still reading an unfinished character or command before adding a report.
    This tracks framing only: it does not interpret or redraw the terminal.
    """

    def __init__(self, write: Callable[[bytes], None]) -> None:
        self._write = write
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._state = "text"
        self._osc = False
        self._lock = threading.Lock()
        self._pending: list[bytes] = []
        self._closed = False

    def enqueue(self, report: bytes) -> None:
        """Accept a complete record from a worker without writing terminal bytes."""
        with self._lock:
            if not self._closed:
                self._pending.append(report)

    def forward(self, data: bytes) -> None:
        """Forward one arbitrary PTY chunk, then publish if its final boundary is safe."""
        self._write(data)
        for char in self._decoder.decode(data):
            if char in "\x18\x1a":  # CAN and SUB cancel an unfinished command.
                self._state = "text"
            elif char == "\x1b":
                self._state = "string-escape" if self._state.startswith("string") else "escape"
            elif self._state.startswith("string"):
                if char == "\x9c" or (self._osc and char == "\x07"):
                    self._state = "text"
                elif self._state == "string-escape":
                    self._state = "text" if char == "\\" else "string"
            elif self._state == "escape":
                if char == "[":
                    self._state = "csi"
                elif char in "]PX^_":  # OSC, DCS, SOS, PM, APC: terminated strings.
                    self._state, self._osc = "string", char == "]"
                elif " " <= char <= "/":
                    self._state = "intermediate"
                elif char >= "0":
                    self._state = "text"
            elif self._state == "csi" and "@" <= char <= "~":
                self._state = "text"
            elif self._state == "intermediate" and "0" <= char <= "~":
                self._state = "text"
            elif self._state == "text":
                if char == "\x9b":
                    self._state = "csi"
                elif char in "\x90\x98\x9d\x9e\x9f":
                    self._state, self._osc = "string", char == "\x9d"
        self.flush()

    def _take(self, *, close: bool = False) -> tuple[bytes, ...]:
        with self._lock:
            self._closed |= close
            reports = tuple(self._pending)
            self._pending.clear()
            return reports

    def _at_boundary(self) -> bool:
        return self._state == "text" and not self._decoder.getstate()[0]

    def flush(self) -> None:
        """Publish queued reports during a quiet interval, if no command is incomplete."""
        if self._at_boundary():
            for report in self._take():
                self._write(report)

    def finish(self) -> None:
        """Close after the child exits, ignoring any delayed worker publications.

        A child can exit mid-command. Cancel that unfinished command before the
        final namespace clear, so the clear cannot become part of its payload.
        """
        reports = self._take(close=True)
        if reports and not self._at_boundary():
            self._write(b"\x18")
        for report in reports:
            self._write(report)
