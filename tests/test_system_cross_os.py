"""Tests for cross-platform process-rights and machine-wide folder queries."""

from __future__ import annotations

import os
import subprocess
import sys

import ucode.os_compatibility.system_cross_os as system_cross_os

# Captured before the autouse conftest guard replaces it with a stub that always says "not admin".
_REAL_IS_ADMIN = system_cross_os.is_admin


def test_process_running():
    assert system_cross_os.process_running(os.getpid())
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert not system_cross_os.process_running(child.pid)
    assert not system_cross_os.process_running(0)
