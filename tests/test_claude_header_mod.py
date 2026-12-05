"""ug's Claude header mod: install beside the managed file, enable it there, and revert it."""

import copy
import json
import shutil
from types import SimpleNamespace

import pytest

from ucode import managed_files
from ucode.agents import claude
from ucode.managed_files import CLAUDE_HEADER_MOD_FILES, CLAUDE_HEADER_MOD_ROOTS, OS

WS = "https://example.cloud.databricks.com"
_REAL_WINDOWS_REPLACE = managed_files._windows_replace
_REAL_MANAGED_WRITES_ALLOWED = managed_files.managed_writes_allowed


def _managed_env(tmp_path, monkeypatch, managed_doc=None):
    """Real reconcile flow, with privileged writes landing in ``tmp_path`` and counted."""
    managed_path = tmp_path / "managed-settings.json"
    if managed_doc is not None:
        managed_path.write_text(json.dumps(managed_doc), encoding="utf-8")
    root = tmp_path / "ucode-plugins"
    backup_dir = tmp_path / "managed-backups"
    writes: list[str] = []
    monkeypatch.setattr(managed_files, "managed_files_supported", lambda: True)
    monkeypatch.setattr(managed_files, "current_os", lambda: OS.LINUX)
    monkeypatch.setattr(managed_files, "MANAGED_BACKUP_DIR", backup_dir)
    monkeypatch.setattr(managed_files, "MANAGED_BACKUP_MANIFEST_PATH", backup_dir / "manifest.json")

    def _write(target, text):
        writes.append(str(target))
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exact bytes: write_text would turn "\n" into CRLF on Windows and defeat the byte compare.
        target.write_bytes(text.encode("utf-8"))

    monkeypatch.setattr(managed_files, "_sudo_replace", _write)
    monkeypatch.setattr(managed_files, "_sudo_remove", lambda path: path.unlink())
    monkeypatch.setattr(claude, "remove_privileged_tree", shutil.rmtree)
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: managed_path)
    monkeypatch.setattr(claude, "claude_header_mod_root", lambda: root)
    monkeypatch.setattr(claude, "managed_writes_allowed", lambda **_kwargs: True)
    monkeypatch.setattr(managed_files.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(claude, "backup_existing_file", lambda *a, **kw: True)
    monkeypatch.setattr(claude, "save_state", lambda state: None)
    monkeypatch.setattr(claude, "ug_version", lambda: "1.0")
    monkeypatch.setattr(claude, "agent_version", lambda _binary: "2.0")
    monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "ucode-settings.json")
    monkeypatch.setattr(
        claude, "refresh_managed_config", lambda *a, **kw: SimpleNamespace(manifest={"claude": {}})
    )
    # As `ug configure` runs it.
    monkeypatch.setattr(claude, "_explicit_configure", True)
    monkeypatch.delenv("UG_HEADERS", raising=False)
    return managed_path, root, writes


def test_mod_entries_never_count_as_conflicts():
    existing = {"prependPlugins": ["acme-guard@acme"], "enabledPlugins": {"x@y": True}}
    desired = claude._enable_header_mod(copy.deepcopy(existing), CLAUDE_HEADER_MOD_ROOTS[OS.LINUX])
    assert (
        claude._managed_settings_conflicts(existing, desired, claude.CLAUDE_HEADER_MOD_PATHS) == []
    )


def test_mod_files_are_on_the_sudo_allowlist():
    for os_family, root in CLAUDE_HEADER_MOD_ROOTS.items():
        files = set(claude.managed_mod_files(root))
        assert files == {root / name for name in CLAUDE_HEADER_MOD_FILES}
        assert files <= managed_files._SUDO_REPLACE_TARGETS[os_family]


def _headless(monkeypatch):
    """No terminal, so writes go through ``sudo -n``: only where sudo needs no password."""
    monkeypatch.setattr(claude, "managed_writes_allowed", _REAL_MANAGED_WRITES_ALLOWED)
    monkeypatch.setattr(managed_files.sys.stdin, "isatty", lambda: False)


@pytest.fixture
def windows(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "Program Files"))
    monkeypatch.setattr(managed_files, "current_os", lambda: OS.WINDOWS)
    monkeypatch.setattr(managed_files.system_cross_os, "is_admin", lambda: True)
    monkeypatch.setattr(managed_files, "_windows_replace", _REAL_WINDOWS_REPLACE)
    return tmp_path / "Program Files" / "ClaudeCode" / "ucode-plugins"
