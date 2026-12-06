"""Retain bounded Python thread locations when a unit test fails."""

import json
import os
import re
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest


def _identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.<>-]{1,100}", value) else None


def snapshot():
    frames = sys._current_frames()
    try:
        threads = []
        for ident, frame in list(frames.items())[:32]:
            stack = []
            while frame is not None and len(stack) < 32:
                stack.append(
                    {
                        "file": _identifier(Path(frame.f_code.co_filename).name),
                        "function": _identifier(frame.f_code.co_name),
                        "line": frame.f_lineno,
                    }
                )
                frame = frame.f_back
            threads.append({"ident": ident, "frames": stack, "truncated": frame is not None})
        return {
            "at": datetime.now(UTC).isoformat(),
            "pid": os.getpid(),
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "capture_thread": threading.get_ident(),
            "threads": threads,
            "threads_truncated": len(frames) > len(threads),
        }
    finally:
        frames.clear()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    report = result.get_result()
    if not report.failed:
        return
    try:
        details = {"phase": report.when, "duration": report.duration, **snapshot()}
        encoded = json.dumps(details)
    except Exception:
        # Missing diagnostics must never replace the original failure.
        encoded = '{"capture":"unavailable"}'
    entry = ("worker_thread_snapshot", encoded)
    # JUnit finalizes a case with teardown's properties, including earlier failed phases.
    item.user_properties.append(entry)
    report.user_properties = list(item.user_properties)
    report.sections.append(("Python thread locations (no locals or source text)", encoded))
