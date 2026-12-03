"""Exercise the retry default through each suite's real pytest configuration."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "config",
    [
        "pyproject.toml",
        "tests/integration/pytest.ini",
        "tests/e2e_cuj/pytest.ini",
        "actions/publish-skills/pyproject.toml",
    ],
)
def test_each_suite_retries_failed_cases_once(config, tmp_path):
    script = tmp_path / "test_attempts.py"
    script.write_text(
        """from pathlib import Path
import pytest

@pytest.mark.parametrize("outcome", ["passes", "recovers", "fails"])
def test_attempts(outcome):
    counter = Path(__file__).with_name(outcome)
    attempts = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(attempts))
    if outcome == "recovers":
        assert attempts == 2
    elif outcome == "fails":
        pytest.fail("persistent failure")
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
            str(root / config),
            "--noconftest",
            "-n",
            "0",
            str(script),
            "-q",
        ],
        env={**os.environ, "PYTEST_ADDOPTS": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "1 failed, 2 passed, 2 rerun" in result.stdout, result.stdout
    for outcome, attempts in (("passes", 1), ("recovers", 2), ("fails", 2)):
        assert (tmp_path / outcome).read_text() == str(attempts)
