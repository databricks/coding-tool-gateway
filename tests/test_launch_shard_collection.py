"""Credential-free launch shards must distinguish an empty slice from a bad selection."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import live_shard

ROOT = Path(__file__).resolve().parents[1]
TARGET = "tests/test_e2e.py::TestOpencodeLaunch"
LANE = "launch-opencode"


def run_launch_shard(directory, spec, extra=(), *, report=True):
    directory.mkdir()
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("UG_TEST_SHARD", "UG_E2E_SHARD"))
        and key not in {"PYTEST_ADDOPTS", "UG_QUARANTINE_FILE"}
    }
    environment.update(UCODE_TEST_WORKSPACE="", DATABRICKS_BEARER="")
    if spec:
        environment.update(UG_E2E_SHARD=spec, UG_E2E_SHARD_LANE=LANE)
    if report:
        environment["UG_E2E_SHARD_REPORT"] = str(directory / "e2e-shard-report.json")
    # Use the real Windows plan on every host; only the runner OS boundary is controlled.
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from tests import shard; shard.runner_os = lambda: 'Windows'; "
            "import pytest; raise SystemExit(pytest.main())",
            TARGET,
            "-o",
            "addopts=",
            "-n",
            "0",
            "--reruns",
            "0",
            "-q",
            f"--junitxml={directory / 'junit.xml'}",
            *extra,
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


@pytest.fixture
def empty_launch_shard(tmp_path):
    result = run_launch_shard(tmp_path / "collection", "", ("--collect-only",))
    # The launch lane's cases were removed with the monkeypatch tests; the shard
    # machinery this file checks has nothing to plan until cases are restored.
    if result.returncode == 5:
        pytest.skip(f"{TARGET} collects no tests; nothing to shard")
    assert result.returncode == 0, result.stdout + result.stderr
    items = [
        SimpleNamespace(nodeid=line)
        for line in result.stdout.splitlines()
        if line.startswith(f"{TARGET}::")
    ]
    assert items
    total = live_shard.lane_times(LANE, "Windows")["shards"]
    for index in range(1, total + 1):
        spec = f"{index}/{total}"
        kept, _, _ = live_shard.plan_items(LANE, spec, items, "Windows")
        if not kept:
            return spec
    pytest.fail("The credential-free launch collection has no empty shard")


@pytest.mark.parametrize("extra", [("-k", "no_such_case"), ("-m", "no_such_marker")])
def test_empty_launch_shard_does_not_hide_bad_filters(tmp_path, empty_launch_shard, extra):
    result = run_launch_shard(tmp_path / "shard", empty_launch_shard, extra=extra)
    assert result.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, result.stdout + result.stderr


@pytest.mark.parametrize("sharded, report", [(False, True), (True, False)])
def test_empty_selection_without_a_shard_report_still_fails(
    tmp_path, empty_launch_shard, sharded, report
):
    extra = () if sharded else ("-k", "no_such_case")
    result = run_launch_shard(
        tmp_path / "shard", empty_launch_shard if sharded else "", extra, report=report
    )
    assert result.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, result.stdout + result.stderr
