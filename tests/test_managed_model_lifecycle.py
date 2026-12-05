"""Model-config lifecycle: managed defaults and the available-model list stay in sync as a
developer moves across workspaces.

Regression coverage for AIGTWY-4710. A developer configures, in one home, a sequence of
workspaces: none managed -> managed config A -> managed config B (different list + default) ->
none managed. Switching between managed configs reconciles the generated agent settings to the
*current* config, pruning models the previous config listed. Configuring a workspace with no managed
config clears ug's managed model settings (Claude's picker, Codex's catalog) so an unmanaged
workspace never enforces a stale list inherited from a prior managed config. User-owned keys survive
throughout.

These drive the real resolve + ``write_tool_config`` path against tmp files. The only stubbed
boundaries are the sudo-backed OS-managed write (Claude) and Codex's catalog-build subprocess;
the reconcile logic under test runs for real.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ucode import managed_config, managed_files
from ucode.agents import claude, codex
from ucode.config_io import read_toml_safe
from ucode.managed_config import normalize_managed_config
from ucode.managed_resolve import (
    managed_claude_family_models,
    managed_provider_family_models,
    managed_provider_service,
    resolve_state,
)

MPS = "main.default.anthropic_mps"

WS = "https://example.databricks.com"

# A workspace's own gateway discovery, present regardless of admin curation.
DISCOVERED_CLAUDE = {
    "opus": "system.ai.claude-opus-4-8",
    "sonnet": "system.ai.claude-sonnet-4-6",
    "haiku": "system.ai.claude-haiku-4-5",
}

# Config A / config B model lists. Each agent's config enables only that agent (separation of
# concerns): a Claude config never lists Codex in enabled_agents and vice versa.
CLAUDE_A = [
    "system.ai.claude-opus-4-8",
    "system.ai.claude-sonnet-4-6",
    "system.ai.claude-haiku-4-5",
]
# Config B drops opus from Claude and swaps the Codex model.
CLAUDE_B = ["system.ai.claude-sonnet-5", "system.ai.claude-haiku-4-5"]
CODEX_A = ["system.ai.gpt-5-6-sol", "system.ai.gpt-5-5"]
CODEX_B = ["system.ai.gpt-6-thunder"]

PICKER_KEYS = ("availableModels", "enforceAvailableModels", "modelPicker")


def _claude_agent(models: list[str], defaults: dict[str, str]) -> dict:
    default_models = {"default_model": models[0]}
    default_models.update({f"default_{family}_model": m for family, m in defaults.items()})
    return {
        "agent": "CODING_AGENT_CLAUDE_CODE",
        "config": {"models": {"model_services": models}, "default_models": default_models},
    }


def _codex_agent(models: list[str]) -> dict:
    return {
        "agent": "CODING_AGENT_CODEX",
        "config": {
            "models": {"model_services": models},
            "default_models": {"default_model": models[0]},
        },
    }


def _mps_agent(agent: str, provider: str) -> dict:
    return {"agent": agent, "config": {"models": {"model_provider_service": provider}}}


def _config(*agents: dict) -> dict:
    return {
        "spec_version": 1,
        "default_agent": "CODING_AGENT_CLAUDE_CODE",
        "enabled_agents": list(agents),
    }


# Claude-only configs (no codex in enabled_agents).
CLAUDE_CONFIG_A = _config(
    _claude_agent(CLAUDE_A, {"opus": CLAUDE_A[0], "sonnet": CLAUDE_A[1], "haiku": CLAUDE_A[2]})
)
CLAUDE_CONFIG_B = _config(_claude_agent(CLAUDE_B, {"sonnet": CLAUDE_B[0], "haiku": CLAUDE_B[1]}))
CLAUDE_CONFIG_MPS = _config(_mps_agent("CODING_AGENT_CLAUDE_CODE", MPS))
# Codex-only configs (no claude in enabled_agents).
CODEX_CONFIG_A = _config(_codex_agent(CODEX_A))
CODEX_CONFIG_B = _config(_codex_agent(CODEX_B))
CODEX_CONFIG_MPS = _config(_mps_agent("CODING_AGENT_CODEX", MPS))


def _unauthenticated(*_args, **_kwargs):
    raise RuntimeError("Databricks CLI is not authenticated")


class _Harness:
    """Applies a managed config (or None) for one agent, persisting to tmp files across calls."""

    def __init__(self, tmp_path: Path):
        self.claude_settings = tmp_path / "ucode-settings.json"
        self.claude_managed = tmp_path / "claude-managed-settings.json"
        self.codex_config = tmp_path / "ucode.config.toml"
        self.codex_catalog = tmp_path / "codex-model-catalog.json"

    def apply_claude(self, config: dict | None) -> None:
        base = {"workspace": WS, "codex_models": [], "claude_models": dict(DISCOVERED_CLAUDE)}
        if config is None:
            claude.write_tool_config(base, None, coding_agent_config_defaults={})
            return
        managed = normalize_managed_config(config)
        state = resolve_state(managed, base, "claude")
        provider = managed_provider_service(managed, "claude")
        provider_models = managed_provider_family_models(managed) if provider else None
        defaults = managed_claude_family_models(managed) or {}
        claude.write_tool_config(
            state,
            None,
            provider=provider,
            provider_models=provider_models,
            coding_agent_config_defaults=defaults,
        )

    def apply_codex(self, config: dict | None) -> None:
        base = {"workspace": WS, "codex_models": []}
        if config is None:
            codex.write_tool_config(base)
            return
        managed = normalize_managed_config(config)
        state = resolve_state(managed, base, "codex")
        codex.write_tool_config(state, provider=managed_provider_service(managed, "codex"))

    def claude_files(self) -> tuple[dict, dict]:
        private = (
            json.loads(self.claude_settings.read_text()) if self.claude_settings.exists() else {}
        )
        managed = (
            json.loads(self.claude_managed.read_text()) if self.claude_managed.exists() else {}
        )
        return private, managed

    def codex_doc(self) -> dict:
        return read_toml_safe(self.codex_config) if self.codex_config.exists() else {}

    def codex_listed(self) -> list[str]:
        if not self.codex_catalog.exists():
            return []
        catalog = json.loads(self.codex_catalog.read_text())
        return [m["slug"] for m in catalog.get("models", []) if m.get("visibility") == "list"]


@pytest.fixture
def harness(tmp_path, monkeypatch):
    h = _Harness(tmp_path)
    # No live managed config: fail the token fetch like an unauthenticated Databricks CLI.
    monkeypatch.setattr(managed_config, "get_databricks_token", _unauthenticated)

    # --- Claude: real tmp private file; simulate the sudo-backed OS-managed write on tmp. ---
    monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", h.claude_settings)
    monkeypatch.setattr(claude, "CLAUDE_BACKUP_PATH", tmp_path / "claude.backup.json")
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: h.claude_managed)
    monkeypatch.setattr(claude, "managed_writes_allowed", lambda: True)
    monkeypatch.setattr(claude, "mark_managed_file_verified", lambda *a, **kw: None)
    monkeypatch.setattr(claude, "backup_existing_file", lambda *a, **kw: True)
    monkeypatch.setattr(claude, "save_state", lambda state: None)
    monkeypatch.setattr(claude, "_register_web_search_mcp", lambda *a, **kw: True)
    monkeypatch.setattr(claude, "ug_version", lambda: "1.0")
    monkeypatch.setattr(claude, "agent_version", lambda _binary: "2.0")
    # No admin ever touches this managed file, so the pre-ucode baseline has no picker (None) and
    # ucode's last write is the current file. ucode recorded writing the static picker, so it reverts
    # to that empty baseline (i.e. clears) on a later unmanaged run.
    ug_picker: dict = {}
    monkeypatch.setattr(
        claude,
        "managed_file_snapshots",
        lambda tool, parser: managed_files.ManagedFileSnapshots(
            None,
            json.loads(h.claude_managed.read_text()) if h.claude_managed.exists() else None,
            dict(ug_picker),
        ),
    )
    monkeypatch.setattr(
        claude,
        "record_ug_picker",
        lambda tool, picker: (ug_picker.clear(), ug_picker.update(picker)),
    )
    monkeypatch.setattr(
        claude,
        "read_managed_file",
        lambda path: Path(path).read_text() if Path(path).exists() else None,
    )

    def _write_managed(path, text, **kwargs):
        Path(path).write_text(text)
        return "written"

    monkeypatch.setattr(claude, "reconcile_managed_file", _write_managed)

    # --- Codex: real tmp files; stub the catalog-build subprocess and the OS-managed reconcile. ---
    monkeypatch.setattr(codex, "CODEX_CONFIG_PATH", h.codex_config)
    monkeypatch.setattr(codex, "CODEX_BACKUP_PATH", tmp_path / "codex.backup.toml")
    monkeypatch.setattr(codex, "CODEX_MODEL_CATALOG_PATH", h.codex_catalog)
    monkeypatch.setattr(codex, "agent_version", lambda _binary: "0.134.0")
    monkeypatch.setattr(codex, "ug_version", lambda: "1.0")
    monkeypatch.setattr(codex, "save_state", lambda state: None)
    monkeypatch.setattr(codex, "_reconcile_managed_config", lambda *a, **kw: None)
    monkeypatch.setattr(
        codex,
        "prepare_codex_catalog",
        lambda _binary, names, **kw: {"models": [{"slug": n, "visibility": "list"} for n in names]},
    )
    return h


def test_managed_model_inputs_ignore_per_launch_choices():
    managed = normalize_managed_config(CLAUDE_CONFIG_A)
    inputs = claude.managed_model_inputs({"workspace": WS}, managed)
    assert inputs.route_root_model == CLAUDE_A[0]
    assert inputs.coding_agent_config_defaults == managed_claude_family_models(managed)
    assert inputs.picker_catalog is not None
    assert claude.managed_model_inputs({"workspace": WS}, None) == claude.ManagedModelInputs(
        {}, None, None
    )
