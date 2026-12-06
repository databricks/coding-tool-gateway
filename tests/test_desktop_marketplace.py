"""User-only Desktop configuration with native registration/cache boundaries simulated."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucode import config_io, managed_files
from ucode.agents.desktop import claude as desktop
from ucode.agents.desktop import cowork

WORKSPACE = {"workspace": "https://workspace.example", "profile": "chosen"}
SERVERS = [{"name": "slack", "url": "https://workspace.example/mcp/slack", "clients": ["claude"]}]


@pytest.fixture
def system_source(tmp_path, monkeypatch):
    """Use temporary sources and simulate only native registration/cache commands."""
    return desktop_environment(tmp_path, monkeypatch, managed_files.current_os().value)


def desktop_environment(tmp_path, monkeypatch, platform):
    path = tmp_path.resolve() / "system" / "claude-cowork-marketplace"
    monkeypatch.setattr(managed_files, "current_os", lambda: managed_files.OS(platform))
    monkeypatch.setattr(managed_files.system_cross_os, "is_admin", lambda: True)
    monkeypatch.setattr(cowork, "claude_desktop_root_directory", lambda: tmp_path / "Desktop")
    monkeypatch.setattr(cowork, "records_for_scope", lambda *args: [])
    monkeypatch.setattr(cowork.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    root = tmp_path / "Desktop/local-agent-mode-sessions/account/org"
    root.mkdir(parents=True)
    directory = tmp_path / "Native/configLibrary"
    directory.mkdir(parents=True)
    monkeypatch.setattr(desktop, "claude_desktop_directory", lambda: directory)
    _configure_profile(WORKSPACE["workspace"])

    def native_cli(argv, **kwargs):
        # Model only external Claude registration/cache writes; UG and file writers stay real.
        account = Path(kwargs["env"]["CLAUDE_CONFIG_DIR"])
        registry = account / "cowork_plugins"
        registry.mkdir(parents=True, exist_ok=True)
        known_path = registry / "known_marketplaces.json"
        installed_path = registry / "installed_plugins.json"
        known = config_io.read_json_safe(known_path)
        installed = config_io.read_json_safe(installed_path) or {"plugins": {}}
        args = argv[2:]
        output = {"outcome": "ok"}
        if args[:2] == ["marketplace", "add"]:
            source = Path(args[2])
            manifest = json.loads((source / ".claude-plugin/marketplace.json").read_text())
            known[manifest["name"]] = {"source": {"source": "directory", "path": str(source)}}
        elif args[:2] == ["marketplace", "remove"]:
            known.pop(args[2], None)
        elif args[0] in ("install", "update"):
            name, marketplace = args[1].split("@")
            source = Path(known[marketplace]["source"]["path"]) / "plugins" / name
            manifest = json.loads((source / ".claude-plugin/plugin.json").read_text())
            cache = registry / "cache" / marketplace / name / manifest["version"]
            shutil.copytree(source, cache, dirs_exist_ok=True)
            installed["plugins"][args[1]] = [{"installPath": str(cache)}]
        elif args[0] == "uninstall":
            installed["plugins"].pop(args[1], None)
        elif args[0] == "list":
            output = [{"pluginId": name} for name in installed["plugins"]]
        config_io.atomic_write_json(known_path, known)
        config_io.atomic_write_json(installed_path, installed)
        return SimpleNamespace(returncode=0, stdout=json.dumps(output), stderr="")

    monkeypatch.setattr(cowork.subprocess_cross_os, "run", native_cli)
    return path


def _configure_profile(workspace):
    return desktop.configure_claude_desktop(
        model_ids=["system.ai.claude-sonnet-5"],
        base_url=f"{workspace}/ai-gateway/anthropic",
        helper_command="/usr/bin/ug",
        helper_args=["claude-desktop-auth", "--profile", "chosen"],
    )


def _source(tmp_path, *, plugin_name="ug"):
    source = tmp_path.resolve() / "source"
    (source / ".claude-plugin").mkdir(parents=True)
    (source / ".claude-plugin/marketplace.json").write_text(
        json.dumps(
            {
                "name": cowork.MARKETPLACE_NAME,
                "owner": {"name": "Databricks"},
                "plugins": [{"name": plugin_name, "source": f"./plugins/{plugin_name}"}],
            }
        )
    )
    plugin = source / "plugins" / plugin_name
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": plugin_name, "version": "1.0.0"})
    )
    (plugin / "skills/review").mkdir(parents=True)
    (plugin / "skills/review/SKILL.md").write_text("Review carefully")
    (plugin / "skills/review/image.bin").write_bytes(b"\x00\xff\x80")
    executable = plugin / "skills/review/run.sh"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o755)
    return source
