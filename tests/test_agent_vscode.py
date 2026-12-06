"""Tests for Copilot Chat in VS Code: `ug configure --agents copilot` sets it up, and revert."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from ucode.agents import copilot, vscode

# The conftest fixture stubs these out for every test; the ones here exercise the real lookups.
REAL_FIND_CODE = vscode.find_code
REAL_FIND_COMMAND = vscode._find_command
REAL_FIND_INSTALL = vscode.find_install
REAL_FIRST_CODE_ON_PATH = vscode.first_code_on_path
REAL_INSTALL_LOCATIONS = vscode._install_locations
REAL_RUN_CODE = vscode._run_code
REAL_USER_DIR = vscode.user_dir

WS = "https://ws.cloud.databricks.com"
# What `ug configure` saved for the Copilot CLI, which VS Code reuses.
DISCOVERED = [
    copilot.CopilotModel("system.ai.claude-sonnet-5-5", "anthropic"),
    copilot.CopilotModel("system.ai.gpt-6-luna", "responses", (922_000, 128_000)),
]
STATE = {"workspace": WS, "profile": "dev", "copilot_catalog": copilot.catalog_state(DISCOVERED)}
VERSION = json.loads((vscode.EXTENSION_DIR / "package.json").read_text())["version"]


class FakeCode:
    """Stands in for VS Code's `code` command: records calls and what an install unpacks."""

    def __init__(self, extensions: Path) -> None:
        self.extensions = extensions
        self.fail: str | None = None
        self.calls: list[tuple[str, ...]] = []
        self.paths: list[Path] = []
        self.vsix_entries: list[str] = []
        self.config: dict | None = None

    @property
    def folder(self) -> Path:
        return self.extensions / f"{vscode.EXTENSION_ID}-{VERSION}"

    def __call__(self, code: Path, *args: str) -> subprocess.CompletedProcess:
        self.calls.append(args)
        self.paths.append(code)
        if args[0] == self.fail:
            return subprocess.CompletedProcess(args, 1, "", "boom")
        if args[0] == "--list-extensions":
            listed = f"{vscode.EXTENSION_ID}@{VERSION}\n" if self.folder.exists() else ""
            return subprocess.CompletedProcess(args, 0, "ms-python.python@2026.1.0\n" + listed, "")
        if args[0] == "--install-extension":
            with zipfile.ZipFile(args[1]) as vsix:
                self.vsix_entries = vsix.namelist()
                self.config = json.loads(vsix.read(f"extension/{vscode.CONFIG_FILE}"))
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / vscode.CONFIG_FILE).write_text(json.dumps(self.config))
        if args[0] == "--uninstall-extension":
            shutil.rmtree(self.folder)
        return subprocess.CompletedProcess(args, 0, "", "")


FAKE_INSTALL = vscode.VSCodeInstall(
    Path("/fake/bin/code"), Path("/fake/app"), {"nameShort": "Code", "version": "1.147.0"}
)


@pytest.fixture
def code(monkeypatch):
    fake = FakeCode(vscode.extensions_dir(".vscode"))
    monkeypatch.setattr(vscode, "find_code", lambda: Path("/fake/bin/code"))
    monkeypatch.setattr(vscode, "find_install", lambda prefer_runtime=False: FAKE_INSTALL)
    monkeypatch.setattr(vscode, "first_code_on_path", lambda: Path("/fake/bin/code"))
    monkeypatch.setattr(vscode, "_find_command", lambda command: Path(f"/fake/bin/{command}"))
    monkeypatch.setattr(vscode, "_run_code", fake)
    monkeypatch.setattr(copilot, "launch_token", lambda state, workspace: "token")
    return fake


def _printed(capsys) -> str:
    return " ".join(capsys.readouterr().out.split())


class TestConfigure:
    def test_warns_when_vscode_isnt_found(self, capsys):
        assert not vscode.configure(STATE)

        assert "`code` command wasn't found" in _printed(capsys)


UG_EXE = r"C:\uv\bin\ug.exe"


class TestSeatRelay:
    SEATS = "main.ai.copilot_seats"
    COMMAND = ["/bin/ug", "copilot-seat-runtime", "--provider", SEATS, "--host", WS]

    @pytest.fixture
    def runtime(self, tmp_path):
        path = tmp_path / "vscode-app" / "copilot-runtime"
        path.parent.mkdir()
        path.write_text("")
        return path

    @pytest.fixture
    def seats(self, monkeypatch, runtime):
        monkeypatch.setattr(vscode, "current_os", lambda: vscode.OS.LINUX)
        monkeypatch.setattr(vscode, "uses_seat_relay", lambda state, provider, tool: True)
        monkeypatch.setattr(vscode, "ug_binary", lambda: "/bin/ug")
        monkeypatch.setattr(vscode, "bundled_runtime", lambda code: runtime)

    @staticmethod
    def _settings() -> Path:
        return vscode.user_dir(insiders=False) / "settings.json"

    @staticmethod
    def _wrapper() -> Path:
        return Path(json.loads(TestSeatRelay._settings().read_text())[vscode.RUNTIME_PATH_SETTING])

    @staticmethod
    def _wrappers() -> list[Path]:
        return list(vscode._wrapper_dir(insiders=False).glob("ug-copilot-runtime*"))


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the wrapper")
class TestNodeWrapper:
    """The Windows wrapper, run with Node as VS Code's Copilot SDK runs a `.js` runtime path."""

    @staticmethod
    def _run(tmp_path, command: list[str], *args: str) -> subprocess.CompletedProcess:
        script = vscode._node_wrapper_script(command)
        wrapper = tmp_path / "ug-copilot-runtime-0.js"
        wrapper.write_text(script)
        return subprocess.run(
            ["node", str(wrapper), *args], capture_output=True, text=True, timeout=30
        )

    def test_runs_the_command_with_vscodes_arguments_and_its_exit_code(self, tmp_path):
        echo = [
            sys.executable,
            "-c",
            f"import os, sys; print(os.environ[{copilot.RUNTIME_WRAPPER_PID_ENV!r}].isdigit());"
            " print(sys.argv[1:]); sys.exit(3)",
        ]

        done = self._run(
            tmp_path,
            [*echo, "--runtime", r"C:\VS Code\copilot-runtime.exe", "--"],
            "--headless",
            "--stdio",
            'a "quoted" arg',
        )

        assert done.returncode == 3
        has_pid, argv = done.stdout.strip().splitlines()
        assert has_pid == "True"
        assert argv == str(
            [
                "--runtime",
                r"C:\VS Code\copilot-runtime.exe",
                "--",
                "--headless",
                "--stdio",
                'a "quoted" arg',
            ]
        )

    def test_passes_stdio_through(self, tmp_path):
        cat = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"]
        script = vscode._node_wrapper_script(cat)
        wrapper = tmp_path / "w.js"
        wrapper.write_text(script)

        done = subprocess.run(
            ["node", str(wrapper)], input="jsonrpc", capture_output=True, text=True, timeout=30
        )

        assert done.stdout == "JSONRPC"

    def test_a_command_that_cant_start_says_how_to_fix_it(self, tmp_path):
        missing = str(tmp_path / "no-such-ug")

        done = self._run(tmp_path, [missing, "copilot-seat-runtime"])

        assert done.returncode == 1
        assert f"[ucode] Couldn't start {missing}. Rerun `ug configure --agents copilot`." in (
            done.stderr
        )
        assert done.stdout == ""


class TestAuthCommand:
    def test_pat_and_custom_oauth(self):
        assert "--use-pat" in vscode.auth_command({**STATE, "use_pat": True})
        custom = {
            "client_id": "c",
            "redirect_url": "http://localhost:8020",
            "scopes": "all-apis",
            "profile": "custom",
        }
        assert "--profile custom" in vscode.auth_command({"workspace": WS, "custom_oauth": custom})


MANAGED_OFF = {**STATE, "copilot_vscode_integration": False}
