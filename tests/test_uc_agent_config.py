"""Tests for Unity Catalog AGENT_CONFIG fetch, schema_version gating, and UC Volume native files."""

from __future__ import annotations

import json

import pytest

import ucode.databricks as db_mod
import ucode.managed_config as mc_mod
import ucode.native_config_files as ncf_mod
import ucode.published_agent_config as pac_mod


def _uc_response(
    resolved: dict,
    *,
    name: str = "system.ai.ug_client_config",
    schema_version: str = "1.0",
    update_time: str = "2026-11-26T12:00:00Z",
) -> dict:
    return {
        "name": name,
        "schema_version": schema_version,
        "update_time": update_time,
        "resolved_config_json": json.dumps(resolved),
    }


class TestUcAgentConfigFetchAndGate:
    def test_default_fetches_system_ai_ug_client_config(self, monkeypatch):
        seen: list[str] = []
        uc_payload = _uc_response(
            {
                "default_agent": "claude_code",
                "enabled_agents": ["claude_code"],
                "agent_configs": {
                    "claude_code": {
                        "default_models": {"default_model": "databricks-claude-sonnet-4-6"},
                        "tracing": {"enabled": True},
                        "agent_native_config": {
                            "claude_code": {
                                "managed_settings_json": "/Volumes/system/ai/agent_configs/managed-settings.json"
                            }
                        },
                    }
                },
                "mcp_servers": {"sources": ["system.ai.*"]},
                "skills": {"unity_catalog_location": "system.ai"},
            }
        )

        def fake_uc(ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN):
            seen.append(config_fqn)
            return uc_payload, None

        monkeypatch.setattr(mc_mod, "fetch_resolved_uc_agent_config", fake_uc)
        monkeypatch.setattr(
            mc_mod,
            "fetch_managed_coding_agent_configs",
            lambda ws, tok: pytest.fail("legacy endpoint should not be called when UC succeeds"),
        )

        raw, reason = mc_mod.get_managed_config("https://ws.cloud.databricks.com", "tok")
        assert reason is None
        assert raw == uc_payload
        assert seen == ["system.ai.ug_client_config"]

        manifest = mc_mod.normalize_managed_config(raw)
        assert manifest["name"] == "system.ai.ug_client_config"
        assert manifest["default_agent"] == "claude"
        assert manifest["enabled_agents"]["claude"]["model_config"]["default_model"] == (
            "databricks-claude-sonnet-4-6"
        )
        assert manifest["enabled_agents"]["claude"]["otel_tracing_enabled"] is True
        assert manifest["enabled_agents"]["claude"]["claude_code"] == {
            "managed_settings_json": "/Volumes/system/ai/agent_configs/managed-settings.json"
        }
        assert manifest["mcp_servers"] == {"sources": ["system.ai.*"]}
        assert manifest["skills"] == {"unity_catalog_location": "system.ai"}

    def test_explicit_config_fqn_does_not_fallback_on_404(self, monkeypatch):
        monkeypatch.setattr(
            mc_mod,
            "fetch_resolved_uc_agent_config",
            lambda ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN: (
                None,
                "HTTP 404 Not Found: NOT_FOUND",
            ),
        )
        monkeypatch.setattr(
            mc_mod,
            "fetch_managed_coding_agent_configs",
            lambda ws, tok: pytest.fail("explicit --config must not fall back to legacy endpoint"),
        )

        raw, reason = mc_mod.get_managed_config(
            "https://ws.cloud.databricks.com", "tok", config_fqn="team_cat.ai.pilot_agents"
        )
        assert raw is None
        assert reason is not None
        assert "team_cat.ai.pilot_agents" in reason

    def test_default_falls_back_to_legacy_when_uc_empty_placeholder(self, monkeypatch):
        legacy = {
            "name": "coding-agent-configs/legacy",
            "default_agent": "CODING_AGENT_CLAUDE_CODE",
            "enabled_agents": [{"agent": "CODING_AGENT_CLAUDE_CODE", "config": {}}],
        }
        monkeypatch.setattr(
            mc_mod,
            "fetch_resolved_uc_agent_config",
            lambda ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN: (
                _uc_response({}),
                None,
            ),
        )
        monkeypatch.setattr(
            mc_mod,
            "fetch_managed_coding_agent_configs",
            lambda ws, tok: ([legacy], None),
        )

        raw, reason = mc_mod.get_managed_config("https://ws.cloud.databricks.com", "tok")
        assert reason is None
        assert raw == legacy

    def test_permission_denied_is_surfaced_without_fallback(self, monkeypatch):
        monkeypatch.setattr(
            mc_mod,
            "fetch_resolved_uc_agent_config",
            lambda ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN: (
                None,
                "HTTP 403 Forbidden: PERMISSION_DENIED",
            ),
        )
        monkeypatch.setattr(
            mc_mod,
            "fetch_managed_coding_agent_configs",
            lambda ws, tok: pytest.fail("PERMISSION_DENIED must not silently fall back"),
        )

        raw, reason = mc_mod.get_managed_config("https://ws.cloud.databricks.com", "tok")
        assert raw is None
        assert reason is not None
        assert "403" in reason

    @pytest.mark.parametrize("bad_version", ["2.0", "3.1", "invalid", 2])
    def test_unsupported_schema_version_refused(self, monkeypatch, bad_version):
        payload = {
            "name": "system.ai.ug_client_config",
            "schema_version": bad_version,
            "resolved_config_json": "{}",
        }
        monkeypatch.setattr(
            mc_mod,
            "fetch_resolved_uc_agent_config",
            lambda ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN: (payload, None),
        )

        raw, reason = mc_mod.get_managed_config("https://ws.cloud.databricks.com", "tok")
        assert raw is None
        assert reason is not None
        assert "schema_version" in reason
        assert mc_mod._is_unsupported_spec(reason)

    def test_minor_schema_version_1_x_accepted(self, monkeypatch):
        payload = _uc_response({"default_agent": "claude_code"}, schema_version="1.4")
        monkeypatch.setattr(
            mc_mod,
            "fetch_resolved_uc_agent_config",
            lambda ws, tok, config_fqn=mc_mod.DEFAULT_UC_AGENT_CONFIG_FQN: (payload, None),
        )

        raw, reason = mc_mod.get_managed_config("https://ws.cloud.databricks.com", "tok")
        assert reason is None
        assert raw == payload


class TestUcVolumeNativeConfigFiles:
    @pytest.mark.parametrize(
        "valid_path",
        [
            "/Volumes/system/ai/agent_configs/managed-settings.json",
            "/Volumes/main/team_ai/settings/claude/managed-settings.json",
        ],
    )
    def test_valid_volume_paths(self, valid_path):
        assert ncf_mod.validate_uc_volume_file_path(valid_path) == valid_path

    @pytest.mark.parametrize(
        "bad_path",
        [
            "/Workspace/Users/a/managed-settings.json",
            "/Volumes/system/ai/vol",
            "/Volumes/system/ai/vol/../secret.json",
            "/Volumes/system/ai/vol//managed-settings.json",
            "/Volumes/system/ai/vol/bad\\path.json",
            "relative/path.json",
        ],
    )
    def test_invalid_volume_paths_rejected(self, bad_path):
        with pytest.raises(ValueError, match="/Volumes/"):
            ncf_mod.validate_uc_volume_file_path(bad_path)

    def test_downloads_claude_json_and_codex_toml_from_uc_volumes(self, monkeypatch):
        files = {
            "/Volumes/system/ai/agent_configs/managed-settings.json": (
                b'{"permissions": {"deny": ["Bash(rm -rf *)"]}}'
            ),
            "/Volumes/system/ai/agent_configs/config.toml": b'approval_policy = "on-request"\n',
        }

        def fake_download(workspace, token, volume_path, *, max_bytes=1024 * 1024):
            assert token == "caller-tok"
            if volume_path in files:
                return files[volume_path], None
            return None, "HTTP 404 Not Found"

        monkeypatch.setattr(ncf_mod, "download_uc_volume_file", fake_download)

        manifest = {
            "enabled_agents": {
                "claude": {
                    "claude_code": {
                        "managed_settings_json": "/Volumes/system/ai/agent_configs/managed-settings.json"
                    }
                },
                "codex": {"codex": {"config_toml": "/Volumes/system/ai/agent_configs/config.toml"}},
            }
        }
        resolved = ncf_mod.resolve_native_config_files(
            manifest,
            "https://ws.cloud.databricks.com",
            agents=["claude", "codex"],
            token="caller-tok",
        )
        assert resolved["enabled_agents"]["claude"]["claude_code"] == {
            "managed_settings": {"permissions": {"deny": ["Bash(rm -rf *)"]}}
        }
        assert resolved["enabled_agents"]["codex"]["codex"] == {
            "config": {"approval_policy": "on-request"}
        }

    def test_unreadable_volume_file_raises_oserror_before_write(self, monkeypatch):
        monkeypatch.setattr(
            ncf_mod,
            "download_uc_volume_file",
            lambda ws, tok, path, **kw: (None, "HTTP 403 Forbidden: PERMISSION_DENIED"),
        )
        manifest = {
            "enabled_agents": {
                "claude": {
                    "claude_code": {
                        "managed_settings_json": "/Volumes/system/ai/restricted/managed-settings.json"
                    }
                }
            }
        }
        with pytest.raises(OSError, match="403 Forbidden"):
            ncf_mod.resolve_native_config_files(
                manifest,
                "https://ws.cloud.databricks.com",
                agents=["claude"],
                token="caller-tok",
            )

    def test_both_inline_and_file_reference_rejected(self):
        manifest = {
            "enabled_agents": {
                "claude": {
                    "claude_code": {
                        "managed_settings": {"a": 1},
                        "managed_settings_json": "/Volumes/system/ai/vol/managed-settings.json",
                    }
                }
            }
        }
        with pytest.raises(ValueError, match="not both"):
            ncf_mod.resolve_native_config_files(
                manifest,
                "https://ws.cloud.databricks.com",
                agents=["claude"],
                token="caller-tok",
            )

    def test_databricks_fetch_and_download_build_expected_urls(self, monkeypatch):
        called_urls: list[str] = []

        def fake_get_json(url, token, **kwargs):
            called_urls.append(url)
            return {"name": "system.ai.ug_client_config", "schema_version": "1.0"}, None

        def fake_get_bytes(url, token, **kwargs):
            called_urls.append(url)
            return b'{"ok": true}', None

        monkeypatch.setattr(db_mod, "_http_get_json", fake_get_json)
        monkeypatch.setattr(db_mod, "_http_get_bytes", fake_get_bytes)

        payload, err = db_mod.fetch_resolved_uc_agent_config(
            "https://eng-ml-inference.staging.cloud.databricks.com",
            "tok",
            "system.ai.ug_client_config",
        )
        assert err is None
        assert payload["schema_version"] == "1.0"

        data, dl_err = db_mod.download_uc_volume_file(
            "https://eng-ml-inference.staging.cloud.databricks.com",
            "tok",
            "/Volumes/system/ai/agent_configs/managed-settings.json",
        )
        assert dl_err is None
        assert data == b'{"ok": true}'

        assert called_urls == [
            "https://eng-ml-inference.staging.cloud.databricks.com/api/ai-gateway/v2/coding-agent-configs:resolve?config_name=system.ai.ug_client_config",
            "https://eng-ml-inference.staging.cloud.databricks.com/api/2.0/fs/files/Volumes/system/ai/agent_configs/managed-settings.json",
        ]

    def test_published_run_aborts_on_unreadable_volume_file_without_writing(self, monkeypatch):
        monkeypatch.setattr(
            ncf_mod,
            "download_uc_volume_file",
            lambda ws, tok, path, **kw: (None, "HTTP 403 Forbidden: READ VOLUME denied"),
        )
        raw = _uc_response(
            {
                "default_agent": "claude_code",
                "enabled_agents": ["claude_code"],
                "agent_configs": {
                    "claude_code": {
                        "agent_native_config": {
                            "claude_code": {
                                "managed_settings_json": "/Volumes/system/ai/agent_configs/managed-settings.json"
                            }
                        }
                    }
                },
            }
        )
        with pytest.raises(pac_mod.ManagedRunError) as exc_info:
            pac_mod.run(
                key="https://ws.cloud.databricks.com",
                raw=raw,
                agents=["claude"],
                dry_run=True,
                token="caller-tok",
            )
        assert exc_info.value.code == pac_mod.EXIT_FETCH
        assert "READ VOLUME denied" in str(exc_info.value)

    def test_dry_run_prints_resolved_uc_config_once(self, monkeypatch):
        from ucode import config_io

        printed: list[str] = []
        monkeypatch.setattr(
            config_io.console, "print", lambda msg, *a, **kw: printed.append(str(msg))
        )

        raw = _uc_response(
            {
                "default_agent": "claude_code",
                "enabled_agents": ["claude_code"],
                "agent_configs": {
                    "claude_code": {
                        "default_models": {"default_model": "system.ai.claude-opus-5-5"}
                    }
                },
            }
        )
        config_io.set_dry_run(True)
        try:
            mc_mod._print_dry_run_resolved_config(raw)
            mc_mod._print_dry_run_resolved_config(raw)
        finally:
            config_io.set_dry_run(False)

        assert len(printed) == 1
        assert (
            "Resolved configuration (system.ai.ug_client_config, schema_version=1.0)" in printed[0]
        )
        assert '"default_model": "system.ai.claude-opus-5-5"' in printed[0]
