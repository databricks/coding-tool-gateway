"""Execute the live action's cache-key program and parse its shell setup scripts."""

import os
import platform
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from ucode.os_compatibility.system_cross_os import windows_program_files_dir

ACTION = Path(__file__).parents[1] / ".github/actions/live-steps/action.yml"


def shell_programs():
    programs = []
    for block in ACTION.read_text().split("      run: |\n")[1:]:
        lines = []
        for line in block.splitlines():
            if line and not line.startswith("        "):
                break
            lines.append(line)
        programs.append(textwrap.dedent("\n".join(lines)))
    return programs


def cache_key(**changes):
    program = next(code for code in shell_programs() if "BUILD_INPUTS" in code)
    python = program.split("<<'PY' >> \"$GITHUB_OUTPUT\"\n", 1)[1].rsplit("\nPY", 1)[0]
    result = subprocess.run(
        [sys.executable, "-c", python],
        env={
            **os.environ,
            "PACKAGE_INDEX": "https://pypi-proxy.cloud.databricks.com/simple",
            "RUNNER_OS": "Windows",
            "RUNNER_ARCH": "X64",
            "BUILD_INPUTS": "reviewed-build-inputs",
            **changes,
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_build_cache_key_is_stable_and_identifies_the_actual_python():
    key = cache_key()
    assert key == cache_key()
    assert f"-py{platform.python_version()}-" in key


@pytest.mark.parametrize(
    "change",
    [
        {"RUNNER_OS": "Linux"},
        {"RUNNER_ARCH": "ARM64"},
        {"BUILD_INPUTS": "different-build-inputs"},
        {"PACKAGE_INDEX": "https://pypi.org/simple"},
    ],
)
def test_build_cache_never_crosses_platform_input_or_index_boundaries(change):
    assert cache_key(**change) != cache_key()


@pytest.mark.parametrize(
    "index", ["https://private.example/simple", "https://user:secret@pypi.org/simple"]
)
def test_private_or_credentialed_indexes_do_not_select_a_shared_cache(index):
    assert cache_key(PACKAGE_INDEX=index) == ""


def shell_parser_executable(*, platform_name=None):
    platform_name = sys.platform if platform_name is None else platform_name
    if platform_name != "win32":
        bash = shutil.which("bash")
        if bash is None:
            raise RuntimeError("Bash is required to validate live setup scripts")
        return str(Path(bash).absolute())
    bash = windows_program_files_dir() / "Git/bin/bash.exe"
    if not bash.is_file():
        raise RuntimeError(f"Git Bash is required to validate live setup scripts: {bash}")
    return str(bash)


@pytest.mark.parametrize("git_bash_installed", [False, True])
def test_windows_shell_parser_never_selects_the_wsl_launcher(
    tmp_path, monkeypatch, git_bash_installed
):
    """Model launcher locations without executing Windows binaries on a different host."""
    system32 = tmp_path / "Windows/System32"
    system32.mkdir(parents=True)
    wsl = system32 / ("bash.exe" if os.name == "nt" else "bash")
    wsl.write_text("WSL launcher fixture")
    wsl.chmod(0o755)
    monkeypatch.setenv("PATH", str(system32))
    monkeypatch.setenv("PATHEXT", ".EXE")
    assert Path(shutil.which("bash")) == wsl
    program_files = tmp_path / "Program Files"
    monkeypatch.setenv("ProgramW6432", str(program_files))
    git_bash = program_files / "Git/bin/bash.exe"
    if not git_bash_installed:
        with pytest.raises(RuntimeError, match="Git Bash is required"):
            shell_parser_executable(platform_name="win32")
        return
    git_bash.parent.mkdir(parents=True)
    git_bash.write_text("Git Bash selection fixture")
    assert Path(shell_parser_executable(platform_name="win32")) == git_bash


def test_live_setup_shell_programs_parse():
    bash = shell_parser_executable()
    for code in shell_programs():
        result = subprocess.run(
            [bash, "-n"], input=code, capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_shell_parser_rejects_an_unclosed_conditional():
    result = subprocess.run(
        [shell_parser_executable(), "-n"],
        input="if true; then\n",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert result.stderr
