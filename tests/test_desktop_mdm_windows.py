"""Windows publication with real temporary files and simulated OS registry/ACL boundaries."""

import os
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ucode import managed_config, managed_files
from ucode.agents.desktop import mdm, mdm_windows, setup
from ucode.databricks import AnthropicModelCatalog
from ucode.os_compatibility import windows_machine_paths

WINDOWS_REPLACE = managed_files._windows_replace


class Registry:
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    KEY_WOW64_64KEY = 256

    def __init__(self):
        self.values = {"unrelatedControl": (7, 4)}
        self.access = []
        self.fail_write = False

    def OpenKey(self, hive, path, reserved, access):
        assert hive == self.HKEY_LOCAL_MACHINE and path == mdm_windows.POLICY_KEY
        self.access.append(access)
        return nullcontext(self)

    CreateKeyEx = OpenKey

    def QueryInfoKey(self, key):
        return 1, len(self.values), 0

    def EnumValue(self, key, index):
        name = list(self.values)[index]
        return name, *self.values[name]

    def SetValueEx(self, key, name, reserved, kind, value):
        if self.fail_write:
            self.fail_write = False
            raise PermissionError("registry write denied")
        existing = next((k for k in self.values if k.casefold() == name.casefold()), name)
        self.values[existing] = value, kind

    def DeleteValue(self, key, name):
        existing = next((k for k in self.values if k.casefold() == name.casefold()), None)
        if existing is None:
            raise FileNotFoundError(name)
        del self.values[existing]


@pytest.fixture
def machine(tmp_path, monkeypatch):
    root = tmp_path / "Program Files"
    root.mkdir()
    monkeypatch.setattr(managed_files, "current_os", lambda: managed_files.OS.WINDOWS)
    monkeypatch.setattr(managed_files.system_cross_os, "windows_program_files_dir", lambda: root)
    monkeypatch.setattr(managed_files.system_cross_os, "is_admin", lambda: True)
    monkeypatch.setattr(
        managed_files, "claude_desktop_org_plugin_path", lambda: root / "Claude/org-plugins/ug"
    )
    monkeypatch.setattr(managed_files, "_windows_replace", WINDOWS_REPLACE)
    # Linux has no Windows DACLs or registry. Keep publication, rollback and ownership logic real.
    monkeypatch.setattr(windows_machine_paths, "validate", lambda path, **kw: None)
    registry = Registry()
    monkeypatch.setattr(mdm_windows, "_registry", lambda: registry)
    source = tmp_path / "generated-plugin"
    (source / ".claude-plugin").mkdir(parents=True)
    (source / ".claude-plugin/plugin.json").write_text('{"name":"ug","version":"1"}')
    runtime = managed_files.windows_desktop_mdm_root()
    return SimpleNamespace(
        root=root,
        registry=registry,
        source=source,
        runtime=runtime,
        plugin=managed_files.claude_desktop_org_plugin_path(),
        files={runtime / "runtime.py": b"runtime", runtime / "otel-headers.cmd": None},
        policy={"inferenceProvider": "gateway", "inferenceCredentialHelper": "shared-python"},
    )


@pytest.fixture
def workspace(machine, monkeypatch):
    runtime = {name: str(machine.root / name / name) for name in ("python", "claude", "databricks")}
    monkeypatch.setattr(mdm, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(mdm, "_runtime", lambda: runtime)
    monkeypatch.setattr(mdm.databricks, "get_databricks_token", lambda *a: "provisioning-secret")
    manifest = {
        "enabled_agents": [
            {"agent": "CODING_AGENT_CLAUDE_CODE", "config": {"tracing": {"enabled": True}}}
        ],
        "mcp_servers": {"names": ["system.ai.github"]},
        "skills": {"names": ["main.team.deferred"]},
    }
    monkeypatch.setattr(
        managed_config, "fetch_managed_coding_agent_configs", lambda *a: ([manifest], None)
    )
    monkeypatch.setattr(
        setup,
        "list_anthropic_model_catalog",
        lambda *a, **kw: AnthropicModelCatalog(
            model_ids=["system.ai.claude-haiku-4-5"], model_id_to_display_name={}
        ),
    )
    monkeypatch.setattr(
        mdm, "_download_skills", Mock(side_effect=AssertionError("Skills are deferred"))
    )
    return manifest, runtime


def test_hard_linked_package_files_are_accepted_but_symlinks_are_not(tmp_path):
    cached = tmp_path / "cache-file.py"
    cached.write_text("installed from uv's cache")
    linked = tmp_path / "linked.py"
    os.link(cached, linked)
    windows_machine_paths.reject_links(linked)
    symlink = tmp_path / "symlink.py"
    symlink.symlink_to(cached)
    with pytest.raises(RuntimeError, match="linked machine path"):
        windows_machine_paths.reject_links(symlink)
