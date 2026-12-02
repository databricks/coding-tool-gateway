"""Tests for launch failure evidence and rerun reporting."""

import os
import re
import subprocess
import sys
from pathlib import Path

from tests.e2e_diagnostics import sanitize


def test_sanitize_known_secrets_and_unrecognized_secret_fields():
    text = 'token="unknown" Bearer-env-value key=unrelated '
    text += 'authorization: Bearer another-token a-secret-with-"quote'
    actual = sanitize(
        text,
        {"DATABRICKS_BEARER": "Bearer-env-value", "OTHER_CLIENT_SECRET": 'a-secret-with-"quote'},
    )
    assert "unknown" not in actual
    assert "Bearer-env-value" not in actual
    assert "another-token" not in actual
    assert 'a-secret-with-"quote' not in actual
    assert "key=unrelated" in actual


def test_sanitize_escaped_and_explicit_secrets():
    secret = 'synthetic"credential\\path'
    import json

    actual = sanitize(f"{secret} {json.dumps(secret)[1:-1]} {secret!r}", {}, (secret,))
    assert secret not in actual
    assert json.dumps(secret)[1:-1] not in actual
    assert actual.count("<redacted>") == 3


def test_rerun_reports_first_timeout_with_redacted_partial_streams(tmp_path):
    script = tmp_path / "test_launch.py"
    script.write_text(
        """import json
import os
import sys
from pathlib import Path
from tests.test_e2e import _launch_case_tag, _run_agent

def test_launch_pi_per_model(_launch_case_tag):
    assert json.loads(os.environ["AI_GATEWAY_REQUEST_TAGS"])["ug_ci_case"] == _launch_case_tag
    marker = Path(os.environ["MARKER"])
    if not marker.exists():
        marker.touch()
        _run_agent([sys.executable, "-c", "import sys,time; print('partial out secret-value', flush=True); print('partial err secret-value', file=sys.stderr, flush=True); time.sleep(5)"], timeout=1)
""",
        encoding="utf-8",
    )
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            os.devnull,
            "-p",
            "tests.e2e_diagnostics",
            str(script),
            "-v",
            "-rR",
            "--reruns",
            "1",
            "--only-rerun",
            "TimeoutExpired",
            "--rerun-show-tracebacks",
        ],
        cwd=root,
        env={**os.environ, "DATABRICKS_BEARER": "secret-value", "MARKER": str(tmp_path / "marker")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "RERUN" in output and "PASSED" in output
    assert "TimeoutExpired" in output
    assert re.search(r"ug_ci_case=[0-9a-f]{24}", output)
    assert "partial out <redacted>" in output and "partial err <redacted>" in output
    assert "secret-value" not in output
