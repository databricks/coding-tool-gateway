"""Tests for managed_config.py — fetch/normalize/persist of the admin-authored managed config."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

import ucode.managed_config as mc_mod
import ucode.managed_files as mf_mod
from ucode.managed_config import (
    load_managed_configuration,
    managed_config_is_newer,
    managed_update_time,
    normalize_managed_config,
    refresh_managed_config,
    save_managed_state,
)
from ucode.managed_resolve import managed_static_models
from ucode.managed_setup import serialize_managed_config

# A CodingAgentConfig in the current agent-config wire shape as emitted by ai-gateway-api.
# The wire format uses: default_models map (not separate default_model + default_alias_models),
# model field names (model_services, unity_catalog_location), tier field names
# (recommended_agent, recommended_model), and mcp_servers/skills as a names-or-location selector.
RAW_MANIFEST = {
    "spec_version": 1,
    "retrieved_time": "2026-09-09T22:00:00Z",
    "default_agent": "CODING_AGENT_CLAUDE_CODE",
    "enabled_agents": [
        {
            "agent": "CODING_AGENT_CLAUDE_CODE",
            "config": {
                "models": {
                    "model_services": [
                        "system.ai.claude-opus-4-8",
                        "system.ai.claude-sonnet-4-6",
                        "system.ai.claude-haiku-4-5",
                    ],
                },
                "default_models": {
                    "default_model": "system.ai.claude-opus-4-8",
                    "default_opus_model": "system.ai.claude-opus-4-8",
                    "default_sonnet_model": "system.ai.claude-sonnet-4-6",
                    "default_haiku_model": "system.ai.claude-haiku-4-5",
                },
                "smart_routing": {"enabled": True},
                "tracing": {"enabled": True},
                "http_headers": {"x-databricks-workspace": "eng-ml-inference"},
                "agent_native_settings": {"allowManagedMcpServersOnly": True, "env": {"FOO": "1"}},
            },
        },
        {
            "agent": "CODING_AGENT_CODEX",
            "config": {
                "models": {"model_provider_service": "main.default.openai-mps"},
                "default_models": {"default_model": "gpt-5.4"},
            },
        },
    ],
    "mcp_servers": {"names": ["system.ai.github", "main.default.jira"]},
    "skills": {"names": ["system.ai.pdf-extraction"]},
    "smart_defaults": {
        "budget_id": "c6563b45-df9a-4b19-afb2-d42dc2b52576",
        "tiers": [
            {
                "spending_percentage": 0.9,
                "recommended_agent": "CODING_AGENT_CODEX",
                "recommended_model": "gpt-5.4",
            },
        ],
    },
}

# A legacy cache/API response from before the server renamed ``spend_tiers`` to
# ``smart_defaults``. It is accepted only when the current key is absent.
LEGACY_RAW_MANIFEST = {
    **{key: value for key, value in RAW_MANIFEST.items() if key != "smart_defaults"},
    "spend_tiers": RAW_MANIFEST["smart_defaults"],
}


class TestNormalize:
    def test_maps_agents_to_tool_names(self):
        cfg = normalize_managed_config(RAW_MANIFEST)
        assert cfg["default_agent"] == "claude"
        assert set(cfg["enabled_agents"]) == {"claude", "codex"}

    def test_github_copilot_maps_to_copilot(self):
        raw = {
            "default_agent": "CODING_AGENT_GITHUB_COPILOT",
            "enabled_agents": [{"agent": "CODING_AGENT_GITHUB_COPILOT", "config": {}}],
        }
        cfg = normalize_managed_config(raw)
        assert cfg["default_agent"] == "copilot"
        assert set(cfg["enabled_agents"]) == {"copilot"}

    def test_claude_alias_models_map_to_family_slots(self):
        claude = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["claude"]
        assert claude["model_config"]["default_models_by_model_family"] == {
            "default_opus_model": "system.ai.claude-opus-4-8",
            "default_sonnet_model": "system.ai.claude-sonnet-4-6",
            "default_haiku_model": "system.ai.claude-haiku-4-5",
        }
        assert claude["model_config"]["default_model"] == "system.ai.claude-opus-4-8"

    def test_http_headers_map_to_http_headers(self):
        claude = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["claude"]
        assert claude["http_headers"] == {"x-databricks-workspace": "eng-ml-inference"}

    def test_settings_are_carried_verbatim(self):
        agents = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]
        assert agents["claude"]["agent_native_settings"] == {
            "allowManagedMcpServersOnly": True,
            "env": {"FOO": "1"},
        }
        assert "agent_native_settings" not in agents["codex"]

    def test_agent_native_config_variants(self):
        raw = {
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CLAUDE_CODE",
                    "config": {
                        "agent_native_config": {
                            "claude_code": {"managed_settings": {"cleanupPeriodDays": 7}}
                        }
                    },
                },
                {
                    "agent": "CODING_AGENT_CODEX",
                    "config": {
                        "agent_native_config": {
                            "codex": {
                                "config": {"model_reasoning_effort": "high"},
                                "requirements": {"allowed_sandbox_modes": ["read-only"]},
                            }
                        }
                    },
                },
            ]
        }
        agents = normalize_managed_config(raw)["enabled_agents"]
        assert agents["claude"] == {"claude_code": {"managed_settings": {"cleanupPeriodDays": 7}}}
        assert agents["codex"] == {
            "codex": {
                "config": {"model_reasoning_effort": "high"},
                "requirements": {"allowed_sandbox_modes": ["read-only"]},
            }
        }

    def test_flat_variants_outside_agent_native_config_are_ignored(self):
        # Fields 13 and 14 held the variants directly on AgentConfig; the server reserves them now.
        raw = {
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CLAUDE_CODE",
                    "config": {"claude_code": {"managed_settings": {"cleanupPeriodDays": 7}}},
                }
            ]
        }
        assert "claude_code" not in normalize_managed_config(raw)["enabled_agents"]["claude"]

    def test_both_native_fields_are_kept(self):
        raw = {
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CLAUDE_CODE",
                    "config": {
                        "agent_native_settings": {"a": 1},
                        "agent_native_config": {"claude_code": {"managed_settings": {"b": 2}}},
                    },
                }
            ]
        }
        assert normalize_managed_config(raw)["enabled_agents"]["claude"] == {
            "agent_native_settings": {"a": 1},
            "claude_code": {"managed_settings": {"b": 2}},
        }

    def test_non_object_settings_are_dropped(self):
        raw = {
            "enabled_agents": [
                {"agent": "CODING_AGENT_CODEX", "config": {"agent_native_settings": "x"}}
            ]
        }
        assert (
            "agent_native_settings" not in normalize_managed_config(raw)["enabled_agents"]["codex"]
        )

    def test_smart_routing_maps_to_agent_switch(self):
        claude = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["claude"]
        assert claude["smart_routing_enabled"] is True

    def test_per_agent_tracing_enabled_is_carried(self):
        claude = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["claude"]
        assert claude["otel_tracing_enabled"] is True

    def test_per_agent_tracing_disabled_is_carried(self):
        raw = {
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CODEX",
                    "config": {"tracing": {"enabled": False}},
                }
            ]
        }
        codex = normalize_managed_config(raw)["enabled_agents"]["codex"]
        assert codex["otel_tracing_enabled"] is False

    def test_copilot_vscode_integration_is_carried(self):
        for enabled in (True, False):
            raw = {
                "enabled_agents": [
                    {
                        "agent": "CODING_AGENT_GITHUB_COPILOT",
                        "config": {"vscode_integration": {"enabled": enabled}},
                    }
                ]
            }
            copilot = normalize_managed_config(raw)["enabled_agents"]["copilot"]
            assert copilot["vscode_integration_enabled"] is enabled

    def test_unset_vscode_integration_is_omitted(self):
        raw = {"enabled_agents": [{"agent": "CODING_AGENT_GITHUB_COPILOT", "config": {}}]}
        copilot = normalize_managed_config(raw)["enabled_agents"]["copilot"]
        assert "vscode_integration_enabled" not in copilot

    def test_workspace_level_tracing_is_ignored(self):
        assert "otel_tracing_enabled" not in normalize_managed_config(
            {"tracing": {"enabled": True}}
        )

    def test_static_model_services_are_carried(self):
        claude = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["claude"]
        assert claude["model_config"]["model_services"] == [
            "system.ai.claude-opus-4-8",
            "system.ai.claude-sonnet-4-6",
            "system.ai.claude-haiku-4-5",
        ]

    def test_sources_are_carried_as_their_own_field(self):
        raw = {
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CLAUDE_CODE",
                    "config": {
                        "models": {
                            "sources": [
                                "main.anthropic.byok.claude-opus-5-5",
                                "system.ai.kimi-k3",
                            ],
                        }
                    },
                }
            ]
        }
        managed = normalize_managed_config(raw)
        model_config = managed["enabled_agents"]["claude"]["model_config"]
        assert model_config["sources"] == [
            "main.anthropic.byok.claude-opus-5-5",
            "system.ai.kimi-k3",
        ]
        assert "model_services" not in model_config
        assert managed_static_models(managed, "claude") == model_config["sources"]
        wire_models = serialize_managed_config(managed)["enabled_agents"][0]["config"]["models"]
        assert wire_models == {"sources": model_config["sources"]}

    def test_unity_catalog_location_is_carried(self):
        raw = {
            "spec_version": 1,
            "enabled_agents": [
                {
                    "agent": "CODING_AGENT_CLAUDE_CODE",
                    "config": {"models": {"unity_catalog_location": "main.agents"}},
                }
            ],
        }
        claude = normalize_managed_config(raw)["enabled_agents"]["claude"]
        assert claude["model_config"]["unity_catalog_location"] == "main.agents"

    def test_mcp_servers_and_skills_carry_names(self):
        cfg = normalize_managed_config(RAW_MANIFEST)
        assert cfg["mcp_servers"] == {"names": ["system.ai.github", "main.default.jira"]}
        assert cfg["skills"] == {"names": ["system.ai.pdf-extraction"]}

    def test_mcp_servers_and_skills_carry_location(self):
        raw = {
            "mcp_servers": {"unity_catalog_location": "main.mcp"},
            "skills": {"unity_catalog_location": "main.skills"},
        }
        cfg = normalize_managed_config(raw)
        assert cfg["mcp_servers"] == {"unity_catalog_location": "main.mcp"}
        assert cfg["skills"] == {"unity_catalog_location": "main.skills"}

    def test_mcp_servers_carry_sources_across_several_schemas(self):
        # `sources` lets one config keep `system.ai` and add a team schema plus a single service.
        raw = {"mcp_servers": {"sources": ["system.ai.*", "main.exa.*", " main.tools.foo ", ""]}}
        cfg = normalize_managed_config(raw)
        assert cfg["mcp_servers"] == {"sources": ["system.ai.*", "main.exa.*", "main.tools.foo"]}

    @pytest.mark.parametrize(
        ("source", "kind"),
        [
            ("system.ai.*", mc_mod.MCP_SOURCE_SCHEMA),
            ("main.tools.github", mc_mod.MCP_SOURCE_NAME),
            ("system.*", None),
            ("a.b.c.d", None),
            ("*", None),
            ("a.b.c*", None),
            ("a.*.*", None),
            ("*.a.b", None),
            ("a..b", None),
            ("a. b.c", None),
            ("a.b. *", None),
        ],
    )
    def test_mcp_source_kind(self, source, kind):
        # The one rule shared by the resolver, MDM, and export validation.
        assert mc_mod.mcp_source_kind(source) == kind

    def test_skills_ignore_sources(self):
        # Only mcp_servers has `sources`; a stray skills value must not become a selector.
        cfg = normalize_managed_config({"skills": {"sources": ["system.ai.*"]}})
        assert "skills" not in cfg

    def test_codex_provider_service(self):
        codex = normalize_managed_config(RAW_MANIFEST)["enabled_agents"]["codex"]
        assert codex["model_config"]["model_provider_service"] == "main.default.openai-mps"
        assert codex["model_config"]["default_model"] == "gpt-5.4"

    def test_smart_defaults_carries_budget_id_and_tiers(self):
        cfg = normalize_managed_config(RAW_MANIFEST)
        assert cfg["smart_defaults"]["budget_id"] == "c6563b45-df9a-4b19-afb2-d42dc2b52576"
        assert cfg["smart_defaults"]["tiers"][0]["recommended_agent"] == "codex"

    def test_legacy_spend_tiers_fall_back_to_smart_defaults(self):
        cfg = normalize_managed_config(LEGACY_RAW_MANIFEST)
        assert cfg["smart_defaults"] == normalize_managed_config(RAW_MANIFEST)["smart_defaults"]
        assert "spend_tiers" not in cfg

    def test_smart_defaults_take_precedence_over_legacy_spend_tiers(self):
        raw = {
            **LEGACY_RAW_MANIFEST,
            "smart_defaults": {"budget_id": "new-budget"},
        }
        assert normalize_managed_config(raw)["smart_defaults"] == {"budget_id": "new-budget"}

    @pytest.mark.parametrize("smart_defaults", [None, {}, {"tiers": []}])
    def test_explicit_empty_smart_defaults_do_not_resurrect_legacy(self, smart_defaults):
        raw = {**LEGACY_RAW_MANIFEST, "smart_defaults": smart_defaults}
        assert "smart_defaults" not in normalize_managed_config(raw)

    def test_spec_version_not_carried_into_internal_manifest(self):
        # Kept out so the serialize/normalize round trip (which never sees spec_version) is unaffected.
        assert "spec_version" not in normalize_managed_config(RAW_MANIFEST)


WORKSPACE = "https://ws.example.com"

# A normalized managed config, as `normalize_managed_config` produces it.
MANAGED = {
    "default_agent": "claude",
    "enabled_agents": {
        "claude": {
            "model_config": {
                "default_model": "system.ai.claude-opus-5",
                "default_models_by_model_family": {"default_opus_model": "system.ai.claude-opus-5"},
            }
        }
    },
}


def _state(**overrides) -> dict:
    state = {"workspace": WORKSPACE, "managed_configs": {"claude": {"keys": []}}}
    state.update(overrides)
    return state


class TestMachinePolicyRefresh:
    @pytest.fixture(autouse=True)
    def _stub_fetch(self, monkeypatch):
        monkeypatch.setattr(mc_mod, "get_databricks_token", lambda ws, profile: "tok")
        monkeypatch.setattr(mc_mod, "get_managed_config", lambda ws, token: (RAW_MANIFEST, None))

    def test_configure_installs_the_policy(self):
        refresh_managed_config(_state(), force_refresh=True)

        assert load_managed_configuration(WORKSPACE) == RAW_MANIFEST

    def test_launch_never_removes_another_workspaces_policy(self):
        """Only `ug configure` changes the machine's workspace; a launch is refused instead."""
        save_managed_state("https://other.example.com", RAW_MANIFEST)

        with pytest.raises(RuntimeError, match="the launch was refused"):
            refresh_managed_config(_state())

        assert load_managed_configuration("https://other.example.com") == RAW_MANIFEST

    def test_launch_for_another_workspace_without_policy_keeps_it(self):
        """Only an explicit configure may remove another workspace's policy."""
        save_managed_state("https://other.example.com", RAW_MANIFEST)

        save_managed_state(WORKSPACE, {}, allow_sudo=False)

        assert load_managed_configuration("https://other.example.com") == RAW_MANIFEST

    @staticmethod
    def _invalidate_saved_read():
        """Make the next launch look like nothing is saved, as when the installed file changed."""
        stamps = json.loads(mc_mod.REFRESH_TS_PATH.read_text())
        stamps[WORKSPACE]["policy_fingerprint"] = None
        mc_mod.REFRESH_TS_PATH.write_text(json.dumps(stamps))

    @staticmethod
    def _deny_policy_updates(monkeypatch):
        warnings = []

        def denied(*args, **kwargs):
            raise RuntimeError("administrator update required")

        monkeypatch.setattr(mc_mod, "update_workspace_policy", denied)
        monkeypatch.setattr(mc_mod, "print_warning", warnings.append)
        return warnings


_REAL_UPDATE_WORKSPACE_POLICY = mf_mod.update_workspace_policy
_REAL_WINDOWS_REPLACE = mf_mod._windows_replace


class TestWindowsInstalledPolicy:
    """Windows holds the installed policy under ProgramData and follows the Linux/macOS rules."""

    @pytest.fixture(autouse=True)
    def windows(self, tmp_path, monkeypatch):
        path = tmp_path / "ProgramData" / "UnityGateway" / "managed-settings.json"
        monkeypatch.setattr(mc_mod, "get_databricks_token", lambda ws, profile: "tok")
        monkeypatch.setattr(mc_mod, "get_managed_config", lambda ws, token: (RAW_MANIFEST, None))
        for module in (mc_mod, mf_mod):
            monkeypatch.setattr(module, "current_os", lambda: mf_mod.OS.WINDOWS)
        monkeypatch.setattr(mc_mod, "MANAGED_CONFIG_PATH", path)
        monkeypatch.setattr(mf_mod, "UNITY_GATEWAY_MANAGED_SETTINGS_PATH", path)
        monkeypatch.setattr(mc_mod, "update_workspace_policy", _REAL_UPDATE_WORKSPACE_POLICY)
        monkeypatch.setattr(mf_mod, "_windows_replace", _REAL_WINDOWS_REPLACE)
        # Never run the real icacls; record the folder changes instead.
        self.icacls = []

        def run(args, **kwargs):
            self.icacls.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        monkeypatch.setattr(mf_mod.subprocess_cross_os, "run", run)
        self.path = path
        self.set_admin(monkeypatch, True)

    def set_admin(self, monkeypatch, admin):
        monkeypatch.setattr(mf_mod.system_cross_os, "is_admin", lambda: admin)

    def test_foreign_workspace_is_refused(self):
        refresh_managed_config(_state(), force_refresh=True)
        foreign = _state(workspace="https://other.example.com")

        with pytest.raises(RuntimeError, match="the launch was refused"):
            refresh_managed_config(foreign)

    def test_only_the_program_data_file_is_read(self, tmp_path):
        # A POSIX-style path under a drive root is never consulted on Windows.
        planted = tmp_path / "etc" / "unitygateway" / "managed-settings.json"
        planted.parent.mkdir(parents=True)
        planted.write_text(
            json.dumps({"workspace": "https://planted.example.com", "config": RAW_MANIFEST}),
            encoding="utf-8",
        )

        assert mc_mod.managed_state_workspace() is None
        assert load_managed_configuration("https://planted.example.com") is None
        refresh_managed_config(_state(), force_refresh=True)
        assert mc_mod.managed_state_workspace() == WORKSPACE

    def test_elevated_revert_removes_the_policy(self):
        refresh_managed_config(_state(), force_refresh=True)

        assert mc_mod.revert_machine_policy() == "removed"
        assert not self.path.exists()


class TestManagedUpdateTime:
    def test_reads_top_level_update_time(self):
        assert managed_update_time({"update_time": "2026-09-11T16:09:31.820Z"}) == (
            "2026-09-11T16:09:31.820Z"
        )

    def test_none_when_absent_or_not_a_dict(self):
        assert managed_update_time({}) is None
        assert managed_update_time(None) is None

    def test_normalize_captures_update_time(self):
        raw = {
            "default_agent": "CODING_AGENT_CLAUDE_CODE",
            "update_time": "2026-09-11T16:09:31.820Z",
        }
        assert normalize_managed_config(raw)["update_time"] == "2026-09-11T16:09:31.820Z"


class TestManagedConfigIsNewer:
    OLDER = {"update_time": "2026-09-11T16:00:00.000Z"}
    NEWER = {"update_time": "2026-09-11T16:09:31.820Z"}

    def test_true_when_fetched_is_newer(self):
        assert managed_config_is_newer(self.NEWER, self.OLDER["update_time"]) is True

    def test_false_when_equal(self):
        assert managed_config_is_newer(self.NEWER, self.NEWER["update_time"]) is False

    def test_false_when_fetched_is_older(self):
        assert managed_config_is_newer(self.OLDER, self.NEWER["update_time"]) is False

    def test_true_when_no_prior_watermark(self):
        # First apply: nothing applied yet, so any fetched config counts as newer.
        assert managed_config_is_newer(self.NEWER, None) is True

    def test_true_when_fetched_has_no_update_time(self):
        # A config without a parseable update_time is treated as newer so a launch re-applies it
        # rather than trusting possibly-stale local settings.
        assert managed_config_is_newer({}, self.NEWER["update_time"]) is True

    def test_true_when_watermark_unparseable(self):
        assert managed_config_is_newer(self.NEWER, "not-a-timestamp") is True

    def test_handles_z_and_offset_suffixes_equivalently(self):
        assert (
            managed_config_is_newer(
                {"update_time": "2026-09-11T16:00:00+00:00"}, "2026-09-11T16:00:00Z"
            )
            is False
        )

    def test_offset_less_timestamp_does_not_raise_against_utc_watermark(self):
        # A stub value with no offset parses tz-naive; comparing it against the tz-aware persisted
        # watermark must not raise TypeError, and must still return a sane bool.
        result = managed_config_is_newer(
            {"update_time": "2024-01-15T10:30:00"}, "2024-01-15T09:00:00Z"
        )
        assert result is True
        assert (
            managed_config_is_newer({"update_time": "2024-01-15T10:30:00"}, "2024-01-15T11:00:00Z")
            is False
        )


class TestRevertMachinePolicy:
    def test_revert_removes_the_installed_policy(self):
        mc_mod.MANAGED_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        mc_mod.MANAGED_CONFIG_PATH.write_text('{"workspace": "x", "config": {}}', encoding="utf-8")

        assert mc_mod.revert_machine_policy() == "removed"
        assert not mc_mod.MANAGED_CONFIG_PATH.exists()


class TestMdmOs:
    """`ug configure --mdm` saves `mdm_os` beside the policy; every run exports it as `MDM_OS`."""

    def _saved(self, path=None) -> dict:
        return json.loads((path or mc_mod.MANAGED_CONFIG_PATH).read_text())

    def _save(self, enabled: bool) -> None:
        mc_mod.request_mdm_os(enabled)
        mc_mod.save_requested_mdm_os()
        mc_mod.request_mdm_os(None)

    def test_saved_beside_the_policy_and_exported(self):
        save_managed_state(WORKSPACE, RAW_MANIFEST)
        self._save(True)
        os.environ.pop("MDM_OS")

        assert self._saved() == {"workspace": WORKSPACE, "config": RAW_MANIFEST, "mdm_os": "Linux"}
        mc_mod.export_mdm_os()
        assert os.environ["MDM_OS"] == "Linux"

    def test_unset_exports_none(self):
        mc_mod.export_mdm_os()
        assert os.environ["MDM_OS"] == "None"

    def test_kept_when_the_policy_changes_or_is_removed(self):
        save_managed_state(WORKSPACE, RAW_MANIFEST)
        self._save(True)

        changed = {**RAW_MANIFEST, "default_agent": "CODING_AGENT_CODEX"}
        save_managed_state(WORKSPACE, changed)
        assert self._saved()["mdm_os"] == "Linux"
        save_managed_state(WORKSPACE, {}, sets_machine_workspace=True)
        assert self._saved() == {"mdm_os": "Linux"}
        assert mc_mod.load_managed_configuration(WORKSPACE) is None
        assert mc_mod.managed_state_workspace() is None

    def test_policy_write_never_applies_the_request(self):
        mc_mod.request_mdm_os(True)
        save_managed_state(WORKSPACE, RAW_MANIFEST)
        assert "mdm_os" not in self._saved()

    def test_saved_without_a_policy(self):
        self._save(True)
        assert self._saved() == {"mdm_os": "Linux"}

    def test_configure_without_mdm_clears_it(self):
        save_managed_state(WORKSPACE, RAW_MANIFEST)
        self._save(True)
        self._save(False)
        assert self._saved() == {"workspace": WORKSPACE, "config": RAW_MANIFEST}
        mc_mod.export_mdm_os()
        assert os.environ["MDM_OS"] == "None"

    def test_configure_without_mdm_removes_a_file_holding_only_it(self):
        self._save(True)
        self._save(False)
        assert not mc_mod.MANAGED_CONFIG_PATH.exists()
