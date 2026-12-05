"""Validate the CI-created observer without installing product instrumentation."""

import runpy
import shutil
import subprocess
from pathlib import Path

write_plugin = runpy.run_path(
    str(Path(__file__).parents[2] / "scripts/cowork-inference/install-observer.py")
)["write_plugin"]


def test_ci_observer_preserves_streams_in_native_host(native_binary, tmp_path):
    plugin = write_plugin(tmp_path / "marketplace", tmp_path / "evidence")
    shutil.copytree(Path(__file__).with_name("cowork_observer_tests"), plugin / "tests")
    for command in ("validate", "test"):
        result = subprocess.run(
            [native_binary, "plugin", command, str(plugin)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "(fail)" not in result.stdout + result.stderr
