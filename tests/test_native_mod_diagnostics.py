"""Exercise native-command timeout diagnostics with real subprocesses."""

import json
import os
import subprocess
import sys

import pytest

from tests.native_claude.command_diagnostics import run_native_mod_command


# The timeout path always burns its full deadline, so only run it where the
# diagnostics feature is enabled (the native-mod CI job) instead of every
# default pytest run.
@pytest.mark.skipif(
    not os.environ.get("UCODE_NATIVE_MOD_DIAGNOSTICS"),
    reason="timeout-path test only runs where native mod diagnostics are enabled",
)
def test_native_mod_diagnostics_records_timeout_without_output(tmp_path):
    marker = "private-command-output"
    args = [
        sys.executable,
        "-u",
        "-c",
        f"import time; print({marker!r}, flush=True); time.sleep(15)",
    ]
    # The helper times the child's whole lifetime from communicate(), so a readiness
    # handshake is not expressible here; 5s keeps a cold-interpreter margin at a
    # bounded per-run cost.
    with pytest.raises(subprocess.TimeoutExpired) as exc:
        run_native_mod_command(
            args, command="test", test_name="sample.test.ts", timeout=5, diagnostics_dir=tmp_path
        )
    # TimeoutExpired.output is bytes on POSIX but str on Windows, even with text=True.
    stdout = exc.value.stdout
    if isinstance(stdout, bytes):
        stdout = stdout.decode()
    assert stdout is not None and marker in stdout
    artifacts = list(tmp_path.glob("*.json"))
    assert len(artifacts) == 1
    contents = artifacts[0].read_text()
    assert marker not in contents
    assert str(tmp_path) not in contents
    payload = json.loads(contents)
    assert payload["event"] == "timeout"
    assert payload["command"] == "test"
    assert payload["test_file"] == "sample.test.ts"
    assert payload["observed_at"] >= payload["started_at"]
    if sys.platform == "linux" and os.path.isdir("/proc"):
        assert payload["processes"] is not None
        assert any(row["pid"] == payload["pid"] for row in payload["processes"])


def test_native_mod_diagnostics_preserves_results_and_capture_errors(tmp_path, capsys):
    diagnostics = tmp_path / "diagnostics"
    result = run_native_mod_command(
        [sys.executable, "-c", "print('done')"],
        command="test",
        test_name="sample.test.ts",
        timeout=5,
        diagnostics_dir=diagnostics,
    )
    assert result.returncode == 0
    assert result.stdout == "done\n"
    assert not diagnostics.exists()

    invalid_dir = tmp_path / "file"
    invalid_dir.write_text("not a directory")
    with pytest.raises(subprocess.TimeoutExpired):
        run_native_mod_command(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            command="validate",
            test_name="sample.test.ts",
            timeout=0.2,
            diagnostics_dir=invalid_dir,
        )
    assert "diagnostics unavailable" in capsys.readouterr().out
