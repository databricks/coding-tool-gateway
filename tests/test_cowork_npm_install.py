import os
import queue
import runpy
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

RETRY_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ci_npm_install.py"


@pytest.mark.parametrize(
    ("failures", "error", "expected_status", "attempts", "prefix"),
    [
        (1, "ENOTFOUND", 0, 2, "npm error"),
        (3, "ENOTFOUND", 7, 3, "npm error"),
        (3, "ENOTFOUND", 7, 3, "npm ERR!"),
        (1, "EAI_AGAIN", 0, 2, "npm error"),
        (3, "EAI_AGAIN", 7, 3, "npm error"),
        (3, "E404", 7, 1, "npm error"),
        (0, "ENOTFOUND", 0, 1, "npm error"),
    ],
)
def test_cowork_npm_install_retries_only_dns_failure(
    monkeypatch, tmp_path, capsys, failures, error, expected_status, attempts, prefix
):
    retry = runpy.run_path(str(RETRY_SCRIPT))
    sleeps = []
    monkeypatch.setitem(retry["install"].__globals__, "time", SimpleNamespace(sleep=sleeps.append))
    state = tmp_path / "attempts"
    installer = tmp_path / "installer.py"
    installer.write_text(
        "import pathlib, sys\n"
        "path = pathlib.Path(sys.argv[1])\n"
        "count = int(path.read_text()) + 1 if path.exists() else 1\n"
        "path.write_text(str(count))\n"
        "if count <= int(sys.argv[2]):\n"
        "    print(sys.argv[4] + ' code ' + sys.argv[3], file=sys.stderr)\n"
        "    print(f'npm error network attempt {count} previous ENOTFOUND', file=sys.stderr)\n"
        "    sys.exit(7)\n"
        "print('installed')\n"
    )
    status = retry["install"](
        [sys.executable, str(installer), str(state), str(failures), error, prefix]
    )
    assert status == expected_status
    assert int(state.read_text()) == attempts
    assert sleeps == [2 * attempt for attempt in range(1, attempts)]
    output = capsys.readouterr().out
    if failures:
        assert f"{prefix} code {error}" in output
        assert f"network attempt {min(failures, attempts)} previous ENOTFOUND" in output
    if attempts > 1:
        assert f"attempt 2/{len(retry['DNS_RETRY_DELAYS_SECONDS']) + 1}" in output
    if status == 0:
        assert "installed" in output


def test_cowork_npm_install_tolerates_unicode_on_legacy_stdout(tmp_path):
    installer = tmp_path / "installer.py"
    installer.write_text("import os\nos.write(1, bytes([0xe4, 0xb8, 0xad, 10]))\n")
    result = subprocess.run(
        [sys.executable, str(RETRY_SCRIPT), sys.executable, str(installer)],
        env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 0
    assert result.stdout.decode("cp1252").splitlines() == ["?"]


def test_cowork_npm_install_streams_output_before_exit(tmp_path):
    installer = tmp_path / "installer.py"
    installer.write_text(
        "import sys\n"
        "print('install started', flush=True)\n"
        "sys.stdin.readline()\n"
        "print('installed', flush=True)\n"
    )
    process = subprocess.Popen(
        [sys.executable, str(RETRY_SCRIPT), sys.executable, str(installer)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    lines = queue.Queue()
    reader = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
    reader.start()
    try:
        assert lines.get(timeout=10).strip() == "install started"
        assert process.poll() is None
        process.stdin.write("continue\n")
        process.stdin.flush()
        assert "installed" in process.communicate(timeout=10)[0]
        assert process.returncode == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        reader.join(timeout=10)
