"""Execute the live action's cache-key program and parse its shell setup scripts."""

import fnmatch
import glob
import os
import platform
import re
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
    selected = shutil.which("bash")
    assert selected is not None
    assert Path(selected) == wsl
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


def live_uploads(runner_temp, artifact_name):
    """Read the composite's upload declarations without a YAML dependency."""
    for step in ACTION.read_text().split("    - name: ")[1:]:
        if "uses: actions/upload-artifact@" not in step:
            continue
        name_match = re.search(r"^        name: (.+)$", step, re.MULTILINE)
        paths_match = re.search(r"        path: \|\n((?:          .+\n)+)", step)
        assert name_match is not None and paths_match is not None
        name, paths = name_match.group(1), paths_match.group(1)
        yield (
            name.replace("${{ env.ARTIFACT_NAME }}", artifact_name),
            [
                line.strip().replace("${{ runner.temp }}", str(runner_temp))
                for line in paths.splitlines()
            ],
        )


def package_upload(paths, destination):
    """Model upload-artifact's common search root, preserving relative file paths."""
    roots = [Path(path.split("*", 1)[0]) if "*" in path else Path(path) for path in paths]
    root = Path(os.path.commonpath(roots))
    for pattern in paths:
        for match in glob.glob(pattern):
            match = Path(match)
            files = match.rglob("*") if match.is_dir() else [match]
            for source in files:
                if source.is_file():
                    target = destination / source.relative_to(root)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)


@pytest.mark.parametrize("prebuild_succeeded", [False, True])
def test_live_upload_preserves_root_reports_and_separates_prebuild(tmp_path, prebuild_succeeded):
    from tests import live_shard
    from tests.test_integration_contract import _fake_lane_artifacts

    runner_temp = tmp_path / "runner"
    integration = runner_temp / "ug-integration"
    build = runner_temp / "ug-live-build"
    integration.mkdir(parents=True)
    build.mkdir()
    (integration / "versions.json").write_text('{"phase": "live"}')
    (build / "versions.json").write_text('{"phase": "build"}')
    (build / "build.log").write_text("build diagnostics")
    if prebuild_succeeded:
        (build / "wheels").mkdir()
        (build / "wheels/ug.whl").write_bytes(b"wheel fixture")
    artifacts = tmp_path / "downloaded"
    lanes = {
        (lane, system): total
        for (lane, system), total in live_shard.expected_shards().items()
        if not lane.startswith(live_shard.LAUNCH_LANE_PREFIX)
    }
    for (lane, system), total in lanes.items():
        _fake_lane_artifacts(artifacts, lane, system, total)
    shard = next(artifacts.iterdir())
    for name in ("junit.xml", "shard-report.json"):
        shutil.copyfile(shard / name, integration / name)
        (shard / name).unlink()
    workflow = (ACTION.parents[3] / ".github/workflows/integration.yml").read_text()
    patterns = re.findall(r"pattern: (.+shard[^\n]*)", workflow)
    artifact_name = "integration-anthropic-mps-claude-windows-latest-shard1"
    assert any(fnmatch.fnmatchcase(artifact_name, pattern) for pattern in patterns)
    uploads = dict(live_uploads(runner_temp, artifact_name))
    live_paths = uploads.pop(artifact_name)
    package_upload(live_paths, shard)
    assert (shard / "versions.json").read_text() == '{"phase": "live"}'
    assert not (shard / "ug-integration").exists()
    assert len(uploads) == 1
    build_name, paths = uploads.popitem()
    assert not any(fnmatch.fnmatchcase(build_name, pattern) for pattern in patterns)
    build_artifact = tmp_path / build_name
    package_upload(paths, build_artifact)
    assert (build_artifact / "versions.json").read_text() == '{"phase": "build"}'
    assert (build_artifact / "build.log").read_text() == "build diagnostics"
    assert (build_artifact / "wheels/ug.whl").exists() == prebuild_succeeded
    recorded = tmp_path / "times.json"
    result = subprocess.run(
        [
            sys.executable,
            str(ACTION.parents[3] / "scripts/live_shard_times.py"),
            str(artifacts),
            str(recorded),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert recorded.is_file()

    shutil.rmtree(shard)
    package_upload(live_paths + paths, shard)
    assert (shard / "ug-integration/junit.xml").is_file()
    result = subprocess.run(
        [
            sys.executable,
            str(ACTION.parents[3] / "scripts/live_shard_times.py"),
            str(artifacts),
            str(recorded),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "missing its shard report or JUnit XML" in result.stdout + result.stderr
