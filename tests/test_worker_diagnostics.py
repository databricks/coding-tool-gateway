"""Failure evidence observes real waiting threads without retaining their data."""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


@pytest.mark.parametrize("outcome", ["failed", "passed", "rerun"])
def test_worker_snapshot_survives_junit_without_private_data(tmp_path, outcome):
    script = tmp_path / "test_wait.py"
    script.write_text(
        """import threading
import pytest

@pytest.fixture
def worker():
    entered = threading.Event()
    release = threading.Event()
    def waiting_for_release():
        private_local = "synthetic-private-local"
        entered.set()
        release.wait(10)
        assert private_local
    thread = threading.Thread(target=waiting_for_release, name="synthetic-private-thread")
    thread.start()
    assert entered.wait(5)
    try:
        yield
    finally:
        release.set()
        thread.join(5)
        assert not thread.is_alive()

def test_wait(worker, request):
    outcome = "OUTCOME"
    if outcome == "failed" or (outcome == "rerun" and request.node.execution_count == 1):
        pytest.fail("original failure", pytrace=False)
""".replace("OUTCOME", outcome),
        encoding="utf-8",
    )
    artifact = tmp_path / "junit.xml"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            os.devnull,
            "--confcutdir",
            str(tmp_path),
            "-p",
            "tests.worker_diagnostics",
            str(script),
            "--reruns",
            "1" if outcome == "rerun" else "0",
            f"--junitxml={artifact}",
            "-q",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "SYNTHETIC_SECRET": "synthetic-private-environment"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == (1 if outcome == "failed" else 0), result.stdout + result.stderr
    root = ET.parse(artifact).getroot()
    records = [
        json.loads(p.attrib["value"])
        for p in root.iter("property")
        if p.attrib["name"] == "worker_thread_snapshot"
    ]
    if outcome == "passed":
        assert records == []
        return
    assert len(records) == (2 if outcome == "rerun" else 1)
    assert all(record == records[0] for record in records)
    assert records[0]["phase"] == "call"
    assert any(
        frame["function"] == "waiting_for_release" and frame["file"] == "test_wait.py"
        for thread in records[0]["threads"]
        for frame in thread["frames"]
    )
    evidence = json.dumps(records)
    assert "synthetic-private" not in evidence
    assert str(tmp_path) not in evidence
    assert len(records[0]["threads"]) <= 32
    assert all(len(thread["frames"]) <= 32 for thread in records[0]["threads"])
    if outcome == "failed":
        assert "original failure" in next(root.iter("failure")).attrib["message"]
