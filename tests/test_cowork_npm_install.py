import runpy
import sys
from pathlib import Path

import pytest

RETRY_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/npm-install.py"


@pytest.mark.parametrize(
    ("failures", "error", "expected_status", "attempts"),
    [
        (1, "ENOTFOUND", 0, 2),
        (3, "ENOTFOUND", 7, 3),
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


def test_cowork_cli_install_entrypoints_use_dns_retry():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/integration.yml").read_text()
    for name in ("Install pinned Claude CLI", "Install staging pinned Claude CLI"):
        step = workflow.split(f"      - name: {name}\n", 1)[1].split("      - name: ", 1)[0]
        assert "scripts/cowork-inference/npm-install.py" in step
        assert "--fetch-retries=0" in step
    windows = (root / "scripts/cowork-inference/install-dependencies.ps1").read_text()
    assert "scripts/cowork-inference/npm-install.py" in windows
    assert "--fetch-retries=0" in windows
