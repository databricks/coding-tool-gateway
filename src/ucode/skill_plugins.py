"""Register UG's bundled skills as a native Codex plugin."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from ucode import config_io, skills
from ucode.constants import AGENT_CODEX, UG_PLUGIN_NAME
from ucode.os_compatibility import subprocess_cross_os

CODEX_MARKETPLACE_NAME = "unity-gateway-skills"
CODEX_PLUGIN_ID = f"{UG_PLUGIN_NAME}@{CODEX_MARKETPLACE_NAME}"


def codex_home(home: Path | None = None) -> Path:
    return (home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")).absolute()


def _section(config: dict, name: str) -> dict:
    section = config.get(name, {})
    if not isinstance(section, dict):
        raise RuntimeError(f"Invalid Codex {name} configuration")
    return section


def _native_command(binary: str, home: Path, args: list[str]) -> None:
    try:
        subprocess_cross_os.run(
            [binary, *args],
            env={**os.environ, "CODEX_HOME": str(home)},
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"Could not update native Codex skills plugin: {subprocess_cross_os.failure_detail(exc)}"
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Could not update native Codex skills plugin: {exc}") from exc


def prepare_codex_plugin(skill_names: list[str], binary: str, home: Path | None = None) -> None:
    """Publish and install the user-scoped plugin through Codex's native CLI."""
    if not Path(binary).is_absolute():
        resolved = shutil.which(binary)
        if not resolved:
            raise RuntimeError(f"Cannot find Codex executable: {binary}")
        binary = str(Path(resolved).absolute())
    root = config_io.APP_DIR / "codex-skill-marketplace"
    root = root.absolute()
    config = config_io.read_toml_safe(codex_home(home) / "config.toml")
    existing = _section(config, "marketplaces").get(CODEX_MARKETPLACE_NAME)
    if existing and (
        not isinstance(existing, dict)
        or existing.get("source_type") != "local"
        or existing.get("source") != str(root)
    ):
        raise RuntimeError(f"Codex marketplace {CODEX_MARKETPLACE_NAME} belongs to another source")
    marker = root / ".ug-owned"
    if root.exists() and (root.is_symlink() or marker.is_symlink() or not marker.is_file()):
        raise RuntimeError(f"Codex marketplace directory is not owned by UG: {root}")
    root.mkdir(parents=True, exist_ok=True)
    marker.touch(exist_ok=True)
    plugin = root / "plugins" / UG_PLUGIN_NAME
    if any(
        path.is_symlink()
        for path in (
            plugin,
            plugin.parent,
            plugin / ".codex-plugin",
            root / ".agents",
            root / ".agents" / "plugins",
        )
    ):
        raise RuntimeError(f"Codex plugin directory is a symbolic link: {plugin}")
    skills.write_plugin_content(plugin, AGENT_CODEX, skill_names)
    digest = skills._bundle_digest(plugin)
    if digest is None:
        raise RuntimeError("Invalid Codex skill plugin content")
    version = f"1.0.{int(digest[:12], 16)}"
    config_io.atomic_write_json(
        plugin / ".codex-plugin" / "plugin.json",
        {"name": UG_PLUGIN_NAME, "version": version, "skills": "./skills/"},
    )
    config_io.atomic_write_json(
        root / ".agents" / "plugins" / "marketplace.json",
        {
            "name": CODEX_MARKETPLACE_NAME,
            "plugins": [{"name": UG_PLUGIN_NAME, "source": f"./plugins/{UG_PLUGIN_NAME}"}],
        },
    )
    codex_home(home).mkdir(parents=True, exist_ok=True)
    for args in (
        ["plugin", "marketplace", "add", str(root), "--json"],
        ["plugin", "add", CODEX_PLUGIN_ID, "--json"],
    ):
        _native_command(binary, codex_home(home), args)


def remove_codex_plugin(binary: str | None = None, home: Path | None = None) -> None:
    """Remove only UG's native registration from this Codex home."""
    target = codex_home(home)
    config = config_io.read_toml_safe(target / "config.toml")
    market = _section(config, "marketplaces").get(CODEX_MARKETPLACE_NAME)
    root = (config_io.APP_DIR / "codex-skill-marketplace").absolute()
    marker = root / ".ug-owned"
    if (
        not isinstance(market, dict)
        or market.get("source_type") != "local"
        or market.get("source") != str(root)
        or root.is_symlink()
        or marker.is_symlink()
        or not marker.is_file()
    ):
        return
    executable = binary or shutil.which("codex")
    if not executable or not Path(executable).is_absolute():
        raise RuntimeError("Cannot remove Codex skills plugin without an absolute Codex executable")
    if CODEX_PLUGIN_ID in _section(config, "plugins"):
        _native_command(executable, target, ["plugin", "remove", CODEX_PLUGIN_ID, "--json"])
    _native_command(
        executable, target, ["plugin", "marketplace", "remove", CODEX_MARKETPLACE_NAME, "--json"]
    )


def installed_codex_skill(name: str, home: Path | None = None) -> bool:
    """Check the enabled native installation and its current bundled resource."""
    try:
        skills._validate_skill_name(name)
        target = codex_home(home)
        config = config_io.read_toml_safe(target / "config.toml")
        market = _section(config, "marketplaces").get(CODEX_MARKETPLACE_NAME, {})
        plugin = _section(config, "plugins").get(CODEX_PLUGIN_ID, {})
        root = (config_io.APP_DIR / "codex-skill-marketplace").absolute()
        if (
            market.get("source_type") != "local"
            or market.get("source") != str(root)
            or plugin.get("enabled") is not True
        ):
            return False
        manifest = json.loads(
            (root / "plugins" / UG_PLUGIN_NAME / ".codex-plugin" / "plugin.json").read_text()
        )
        version = manifest.get("version")
        if (
            manifest.get("name") != UG_PLUGIN_NAME
            or not isinstance(version, str)
            or not version.startswith("1.0.")
            or not version[4:].isdigit()
        ):
            return False
        cached = (
            target
            / "plugins"
            / "cache"
            / CODEX_MARKETPLACE_NAME
            / UG_PLUGIN_NAME
            / version
            / "skills"
            / name
        )
        if any(
            (target / Path(*cached.relative_to(target).parts[:index])).is_symlink()
            for index in range(1, len(cached.relative_to(target).parts) + 1)
        ):
            return False
        manifest_path = cached.parents[1] / ".codex-plugin" / "plugin.json"
        if manifest_path.parent.is_symlink() or manifest_path.is_symlink():
            return False
        cached_manifest = json.loads(manifest_path.read_text())
        if (
            cached_manifest.get("name") != UG_PLUGIN_NAME
            or cached_manifest.get("version") != version
        ):
            return False
        source = skills._skills_source() / name
        expected = skills._bundle_digest(
            source, entrypoint=skills.skill_entrypoint(source, AGENT_CODEX)
        )
        return expected is not None and skills._bundle_digest(cached) == expected
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return False
