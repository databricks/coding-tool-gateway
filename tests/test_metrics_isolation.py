"""Fault the telemetry boundaries while exercising real recorder and command control flow."""

from __future__ import annotations

import subprocess
import sys

HOST = "https://workspace.example.invalid"


def test_process_exits_while_export_worker_is_stalled():
    # A subprocess proves Python itself does not join the worker during shutdown.
    code = """
import os
import threading
import time
from ucode import metrics
from ucode.metrics import exporter
entered = threading.Event()
stalled = threading.Event()
def upload(*args):
    entered.set()
    stalled.wait()
exporter.start_exporter = upload
os.environ['UG_ENABLE_METRICS_EXPORT'] = '1'
metrics.begin('usage')
metrics.record('ug_usage_duration_ms', 12)
metrics.flush()
assert entered.wait(2)
metrics.finish()
print('command completed')
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "command completed\n"
    assert result.stderr == ""
