"""Exercise CLI fixture cleanup before real Cowork settings persistence."""

import os
import subprocess
import sys
from pathlib import Path


def test_cli_state_guard_restores_real_cowork_persistence():
    env = dict(os.environ)
    for name in ("UG_TEST_SHARD", "UG_TEST_SHARD_REPORT", "PYTEST_ADDOPTS"):
        env.pop(name, None)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-n",
            "0",
            "-q",
            "tests/test_cli.py::test_state_write_guard_preserves_agent_settings",
            "tests/test_cli.py::TestHeadlessConfigureModelSource::test_agents_failed_agent_keeps_its_saved_source",
            "tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors[single-model]",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
