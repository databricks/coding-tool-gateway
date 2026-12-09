"""Execute the live action's cache-key program and parse its shell setup scripts."""

import os
import platform
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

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


def test_live_setup_shell_programs_parse():
    for code in shell_programs():
        result = subprocess.run(
            ["bash", "-n"], input=code, capture_output=True, text=True, timeout=10
        )
        assert result.returncode == 0, result.stderr
