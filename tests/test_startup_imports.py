"""Component guards for startup imports and compatible ug/ucode version reporting."""

from __future__ import annotations

import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from ucode import entrypoint

_LAZY_MODULES = (
    "databricks.sdk",
    "httpx",
    "mcp",
    "websockets",
    "ucode.gateway_proxy",
    "ucode.smart_routing.codex_interposer",
)


def _modules_loaded_after(code: str, modules: tuple[str, ...]) -> tuple[str, list[str]]:
    """Run code in a fresh interpreter and report the guarded imports."""
    probe = f"{code}\nimport json, sys\nprint(json.dumps([m for m in {list(modules)!r} if m in sys.modules]))"
    result = subprocess.run(
        [sys.executable, "-c", probe],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    *output, loaded = result.stdout.splitlines()
    return "\n".join(output), json.loads(loaded)


def _write_metadata(root: Path, reported_version: str, distribution: str = "unity_gateway") -> Path:
    metadata = root / f"{distribution}-{reported_version}.dist-info" / "METADATA"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(
        f"Metadata-Version: 2.4\nName: unity-gateway\nVersion: {reported_version}\n",
        encoding="utf-8",
    )
    return metadata


@pytest.mark.parametrize("command", ["ug", "ucode"])
@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_entrypoint_skips_cli_imports(command: str, flag: str) -> None:
    output, loaded = _modules_loaded_after(
        f"import sys\nsys.argv = [{command!r}, {flag!r}]\nfrom ucode.entrypoint import main\nmain()",
        ("ucode.cli", "typer", "ucode.telemetry", "importlib.metadata", *_LAZY_MODULES),
    )

    assert output == version("unity-gateway")
    assert loaded == []


@pytest.mark.parametrize("command", ["ug", "ucode"])
@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version_output_does_not_establish_cli_health(
    tmp_path: Path, command: str, flag: str
) -> None:
    _write_metadata(tmp_path, "1.2.3")
    source = Path(entrypoint.__file__).resolve().parents[1]
    probe = (
        f"import sys\nsys.path[:0] = {[str(tmp_path), str(source)]!r}\n"
        f"sys.argv = [{command!r}, sys.argv[1]]\n"
        "from ucode.entrypoint import main\nmain()"
    )
    # Disable site packages so metadata survives while startup dependencies are absent.
    command_line = [sys.executable, "-I", "-S", "-c", probe]
    reported = subprocess.run(
        [*command_line, flag],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    health = subprocess.run(
        [*command_line, "--help"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert reported.returncode == 0, reported.stderr
    assert reported.stdout == "1.2.3\n"
    assert reported.stderr == ""
    assert health.returncode != 0
    assert "ModuleNotFoundError: No module named 'typer'" in health.stderr


def test_installed_version_matches_importlib_metadata() -> None:
    assert entrypoint._read_installed_version() == version("unity-gateway")


def test_cli_import_defers_subcommand_specific_modules() -> None:
    _, loaded = _modules_loaded_after("import ucode.cli\nimport ucode.agents.claude", _LAZY_MODULES)

    assert loaded == []
