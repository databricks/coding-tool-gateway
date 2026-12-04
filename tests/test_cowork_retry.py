"""Native Cowork retries preserve failed evidence and respect cleanup failures."""

import json
import runpy
from pathlib import Path

import pytest

run_with_retry = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/cowork-inference/retry.py")
)["run_with_retry"]


@pytest.mark.parametrize("statuses", [(0,), (1, 0), (1, 1)])
def test_native_retry_is_limited_and_preserves_evidence(tmp_path, statuses):
    configuration = tmp_path / "configuration.json"
    configuration.write_text('{"label": "test-model"}')
    attempts = []

    def run(attempt):
        attempts.append(attempt)
        assert configuration.read_text() == '{"label": "test-model"}'
        if attempt == 2:
            assert not (tmp_path / "result.json").exists()
            assert json.loads((tmp_path / "attempt-1/result.json").read_text()) == {"passed": False}
            assert (tmp_path / "attempt-1/session.jsonl").read_text() == "first session"
        status = statuses[attempt - 1]
        (tmp_path / "result.json").write_text(json.dumps({"passed": status == 0}))
        (tmp_path / "session.jsonl").write_text("first session" if attempt == 1 else "new session")
        return status

    assert run_with_retry(run, tmp_path) == statuses[-1]
    assert attempts == list(range(1, len(statuses) + 1))
    assert (tmp_path / "attempt-1").exists() == (len(statuses) == 2)


@pytest.mark.parametrize("failure", ["cleanupError", "policyRestoreError", "setupError"])
def test_unsafe_native_failure_is_not_retried(tmp_path, failure):
    attempts = []

    def run(attempt):
        attempts.append(attempt)
        (tmp_path / "result.json").write_text(json.dumps({failure: "failed"}))
        return 1

    assert run_with_retry(run, tmp_path) == 1
    assert attempts == [1]
    assert not (tmp_path / "attempt-1").exists()


def test_native_retry_cli_preserves_arguments_and_sets_the_attempt(tmp_path):
    import os
    import subprocess
    import sys

    script = Path(__file__).parents[1] / "scripts/cowork-inference/retry.py"
    child = (
        "import json,os,pathlib,sys; "
        "p=pathlib.Path(sys.argv[1]); n=int(os.environ['UG_COWORK_ATTEMPT']); "
        "(p/'native-launch.json').write_text(json.dumps({'attempt':n,'argument':sys.argv[2]})); "
        "sys.exit(n==1)"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--evidence",
            str(tmp_path),
            "--report",
            "native-launch.json",
            "--",
            sys.executable,
            "-c",
            child,
            str(tmp_path),
            "argument with spaces",
        ],
        env=dict(os.environ),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for directory, attempt in ((tmp_path / "attempt-1", 1), (tmp_path, 2)):
        assert json.loads((directory / "native-launch.json").read_text()) == {
            "attempt": attempt,
            "argument": "argument with spaces",
        }
