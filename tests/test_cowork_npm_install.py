import queue
import runpy
import subprocess
import sys
import threading
from pathlib import Path

import pytest

RETRY_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/npm-install.py"


@pytest.mark.parametrize(
    ("failures", "error", "expected_status", "attempts"),
    [
        (1, "ENOTFOUND", 0, 2),
        (3, "ENOTFOUND", 7, 3),
        (1, "EAI_AGAIN", 0, 2),
        (3, "EAI_AGAIN", 7, 3),
        (3, "E404", 7, 1),
        (0, "ENOTFOUND", 0, 1),
    ],
)
def test_cowork_npm_install_retries_only_dns_failure(
    monkeypatch, tmp_path, capsys, failures, error, expected_status, attempts
):
    retry = runpy.run_path(str(RETRY_SCRIPT))
    monkeypatch.setattr(retry["time"], "sleep", lambda _: None)
    state = tmp_path / "attempts"
    installer = tmp_path / "installer.py"
    installer.write_text(
        "import pathlib, sys\n"
        "path = pathlib.Path(sys.argv[1])\n"
        "count = int(path.read_text()) + 1 if path.exists() else 1\n"
        "path.write_text(str(count))\n"
        "if count <= int(sys.argv[2]):\n"
        "    print('npm error code ' + sys.argv[3])\n"
        "    print('npm error network previous ENOTFOUND')\n"
        "    sys.exit(7)\n"
        "print('installed')\n"
    )
    status = retry["install"]([sys.executable, str(installer), str(state), str(failures), error])
    assert status == expected_status
    assert int(state.read_text()) == attempts
    output = capsys.readouterr().out
    if failures:
        assert f"npm error code {error}" in output
    if status == 0:
        assert "installed" in output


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
