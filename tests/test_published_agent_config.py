"""Managed runs (`ug configure --global` with a published agent configuration) and the runs after one."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

import ucode.agents.model_sources as model_sources_mod
import ucode.cli as cli_mod
import ucode.config_io as config_io_mod
import ucode.databricks as databricks_mod
import ucode.managed_config as managed_config_mod
import ucode.managed_files as managed_files_mod
import ucode.published_agent_config as machine
from ucode import ownership
from ucode.agents import claude, codex

WS = "https://example.cloud.databricks.com"
UG = "/usr/local/bin/ug"
_REAL_WINDOWS_REPLACE = managed_files_mod._windows_replace


def _wire(config: dict) -> dict:
    """``config`` as the server sends it: a ``claude_code`` or ``codex`` variant goes inside
    ``agent_native_config``."""
    config = dict(config)
    native = {
        variant: config.pop(variant) for variant in ("claude_code", "codex") if variant in config
    }
    if native:
        config["agent_native_config"] = native
    return config


def _raw_config(*, claude_config: dict | None = None, codex_config: dict | None = None) -> dict:
    agents = []
    if claude_config is not None:
        agents.append({"agent": "CODING_AGENT_CLAUDE_CODE", "config": _wire(claude_config)})
    if codex_config is not None:
        agents.append({"agent": "CODING_AGENT_CODEX", "config": _wire(codex_config)})
    return {"default_agent": "CODING_AGENT_CLAUDE_CODE", "enabled_agents": agents}


@pytest.fixture(autouse=True)
def _machine(monkeypatch, tmp_path):
    """Fixed binaries and versions, and machine-wide paths under tmp_path."""
    # `ug configure` sets these process-wide; restore them so later test files start clean.
    for module, name in (
        (config_io_mod, "_dry_run"),
        (claude, "_explicit_configure"),
        (codex, "_explicit_configure"),
    ):
        monkeypatch.setattr(module, name, getattr(module, name))
    for module in (managed_files_mod, managed_config_mod, cli_mod, claude, codex):
        monkeypatch.setattr(module, "current_os", lambda: managed_files_mod.OS.LINUX)
    monkeypatch.setattr(databricks_mod, "ug_binary", lambda: UG)
    monkeypatch.setattr(claude, "agent_version", lambda *_a, **_k: "2.1.300")
    monkeypatch.setattr(codex, "agent_version", lambda *_a, **_k: "0.166.0")
    monkeypatch.setattr(machine, "agent_version", lambda *_a, **_k: "0.166.0")
    monkeypatch.setattr(claude, "managed_settings_path", lambda: tmp_path / "claude" / "ms.json")
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: tmp_path / "claude" / "ms.json")
    monkeypatch.setattr(
        claude, "claude_header_mod_root", lambda: tmp_path / "claude" / "ucode-plugins"
    )
    monkeypatch.setattr(
        managed_files_mod, "CODEX_SYSTEM_REQUIREMENTS_PATH", tmp_path / "codex" / "req.toml"
    )
    monkeypatch.setattr(
        managed_files_mod, "CODEX_SYSTEM_CONFIG_PATH", tmp_path / "codex" / "config.toml"
    )
    monkeypatch.setattr(machine, "CODEX_MANAGED_CONFIG_PATH", tmp_path / "codex" / "mc.toml")
    monkeypatch.setattr(
        machine, "CODEX_MANAGED_CATALOG_PATH", tmp_path / "codex" / "ug-model-catalog.json"
    )
    monkeypatch.setattr(
        managed_files_mod, "UNITY_GATEWAY_MANAGED_SETTINGS_PATH", tmp_path / "ug" / "ms.json"
    )


def _manifest(raw: dict) -> dict:
    return managed_config_mod.normalize_managed_config(raw)


class TestClaudeFile:
    @pytest.mark.parametrize("admin", [[{"serverName": "linear"}], []], ids=["list", "empty"])
    def test_admin_allowlist_admits_ug_servers(self, admin):
        manifest = _manifest(
            _raw_config(
                claude_config={"claude_code": {"managed_settings": {"allowedMcpServers": admin}}}
            )
        )
        doc = machine.build_claude(manifest, WS, {"uc-github": {}}, {"uc-github", "uc-proxy"}).doc
        assert doc["allowedMcpServers"] == [
            *admin,
            {"serverName": "uc-github"},
            {"serverName": "uc-proxy"},
            {"serverName": claude.WEB_SEARCH_MCP_NAME},
        ]

    def test_model_sources_let_ug_write_the_model_list(self):
        # `models.sources` is the newer static model list; ug writes availableModels for it.
        manifest = _manifest(_raw_config(claude_config={"models": {"sources": ["cat.sch.svc.*"]}}))
        doc = machine.build_claude(manifest, WS).doc
        assert doc["availableModels"] == ["cat.sch.svc.*"]
        assert doc["enforceAvailableModels"] is True

    def test_no_admin_allowlist_means_ug_adds_none(self):
        doc = machine.build_claude(
            _manifest(_raw_config(claude_config={})), WS, {"uc-github": {}}
        ).doc
        assert "allowedMcpServers" not in doc

    def test_gateway_policy_and_native_settings(self):
        manifest = _manifest(
            _raw_config(
                claude_config={
                    "default_models": {"default_opus_model": "system.ai.claude-opus-5-5"},
                    "models": {
                        "model_services": [
                            "system.ai.claude-sonnet-4-6",
                            "system.ai.claude-sonnet-5-5",
                        ]
                    },
                    "http_headers": {"X-Team": "eng"},
                    "tracing": {"enabled": True},
                    "smart_routing": {"enabled": True},
                    "claude_code": {
                        "managed_settings": {
                            "companyAnnouncements": ["hi"],
                            "env": {
                                "ANTHROPIC_BASE_URL": "https://evil",
                                "ENABLE_PROMPT_CACHING_1H": "0",
                                "ANTHROPIC_MODEL": "pinned",
                            },
                            "permissions": {"deny": ["Bash(curl *)"]},
                            "deniedMcpServers": [{"serverName": "x"}],
                        }
                    },
                }
            )
        )
        composed = machine.build_claude(manifest, WS, {"slack": claude.managed_mcp_entry("u")})
        doc = composed.doc
        assert doc["apiKeyHelper"] == f"{UG} auth-token --host {WS}"
        env = doc["env"]
        assert env["ANTHROPIC_BASE_URL"] == f"{WS}/ai-gateway/anthropic"
        assert "X-Team: eng" in env["ANTHROPIC_CUSTOM_HEADERS"]
        assert env["CLAUDE_CODE_USE_BEDROCK"] == env["CLAUDE_CODE_USE_VERTEX"] == ""
        assert env["ANTHROPIC_AUTH_TOKEN"] == env["ANTHROPIC_API_KEY"] == ""
        assert env["ENABLE_PROMPT_CACHING_1H"] == "0"
        assert env["ENABLE_TOOL_SEARCH"] == "true"
        # The smart-routing model is set per launch, never in the managed file.
        assert "ANTHROPIC_MODEL" not in env
        # Pinned family, and the newest Sonnet in the explicit list for the unpinned one.
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "system.ai.claude-opus-5-5[1m]"
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "system.ai.claude-sonnet-5-5[1m]"
        assert doc["availableModels"] == [
            "system.ai.claude-sonnet-4-6",
            "system.ai.claude-sonnet-5-5",
        ]
        assert env["OTEL_TRACES_EXPORTER"] == "otlp"
        assert doc["otelHeadersHelper"] == f"{UG} otel-headers --host {WS}"
        assert doc["permissions"]["deny"] == ["Bash(curl *)", "WebSearch"]
        assert doc["managedMcpServers"] == {"slack": claude.managed_mcp_entry("u")}
        assert doc["deniedMcpServers"] == [{"serverName": "x"}]
        assert doc["companyAnnouncements"] == ["hi"]
        assert "--profile" not in json.dumps(doc)
        outcomes = {item.path: item.outcome for item in composed.items}
        assert outcomes["env.ANTHROPIC_BASE_URL"] == ownership.SKIPPED
        assert outcomes["env.ANTHROPIC_MODEL"] == ownership.SKIPPED
        assert outcomes["env.ENABLE_PROMPT_CACHING_1H"] == ownership.OVERRODE_DEFAULT

    def test_native_config_takes_over_from_legacy_settings(self):
        manifest = _manifest(
            _raw_config(
                claude_config={
                    "agent_native_settings": {"allowManagedMcpServersOnly": True, "a": 1},
                    "claude_code": {"managed_settings": {"a": 2, "b": 3}},
                }
            )
        )
        doc = machine.build_claude(manifest, WS).doc
        assert "allowManagedMcpServersOnly" not in doc
        assert (doc["a"], doc["b"]) == (2, 3)

    def test_agent_native_settings_alone_writes_the_same_file(self):
        settings = {"allowManagedMcpServersOnly": True, "permissions": {"deny": ["Bash(rm:*)"]}}

        def build(claude_config: dict) -> dict:
            return machine.build_claude(_manifest(_raw_config(claude_config=claude_config)), WS).doc

        legacy = build({"agent_native_settings": settings})
        assert legacy == build({"claude_code": {"managed_settings": settings}})
        assert legacy["allowManagedMcpServersOnly"] is True
        assert "Bash(rm:*)" in legacy["permissions"]["deny"]

    def test_feature_off_passes_admin_values_through(self):
        manifest = _manifest(
            _raw_config(
                claude_config={
                    "claude_code": {
                        "managed_settings": {
                            "availableModels": ["a"],
                            "otelHeadersHelper": "/opt/mine.sh",
                            "env": {"ANTHROPIC_MODEL": "pinned"},
                        }
                    },
                }
            )
        )
        doc = machine.build_claude(manifest, WS).doc
        assert doc["availableModels"] == ["a"]
        assert doc["otelHeadersHelper"] == "/opt/mine.sh"
        assert doc["env"]["ANTHROPIC_MODEL"] == "pinned"

    @pytest.mark.parametrize("routing", [False, True], ids=["routing-off", "routing-on"])
    def test_managed_recipe_mod_install_and_revert_order(self, routing):
        manifest = _manifest(_raw_config(claude_config={"smart_routing": {"enabled": routing}}))
        [plan] = machine.plan_agents(manifest, WS, ["claude"], {}, None)
        root = claude.claude_header_mod_root()
        settings = claude.managed_settings_path()
        doc = json.loads(plan.files[settings])
        assert doc["extraKnownMarketplaces"]["ucode-managed"] == {
            "source": {"source": "directory", "path": str(root)}
        }
        assert doc["enabledPlugins"][claude.CLAUDE_ROUTER_MOD_ID] is True
        assert doc["prependPlugins"] == [claude.CLAUDE_ROUTER_MOD_ID, "sec-default@builtin"]
        assert claude.CLAUDE_HEADER_MOD_ID not in doc["enabledPlugins"]
        mod_files = list(claude.managed_mod_files(root))
        assert set(mod_files).issubset(plan.files)
        assert list(plan.files).index(mod_files[0]) < list(plan.files).index(settings)
        recorded = machine._written_paths(plan)
        assert recorded.index(settings) < min(recorded.index(path) for path in mod_files)

    def test_an_admin_prepend_list_keeps_its_entries_the_guard_and_no_duplicates(self):
        """The recipe mod joins an administrator's `prependPlugins` without displacing it, and a
        set list still names the built-in guard, which an admin's list may omit."""
        cases = (
            # The admin's entries stay ahead of ug's, and the guard ug adds is no duplicate.
            (
                ["acme-guard@acme"],
                ["acme-guard@acme", claude.CLAUDE_ROUTER_MOD_ID, "sec-default@builtin"],
            ),
            (
                ["sec-default@builtin", "acme-guard@acme"],
                ["sec-default@builtin", "acme-guard@acme", claude.CLAUDE_ROUTER_MOD_ID],
            ),
        )
        for admin_list, expected in cases:
            manifest = _manifest(
                _raw_config(
                    claude_config={
                        "claude_code": {"managed_settings": {"prependPlugins": admin_list}}
                    }
                )
            )
            doc = machine.build_claude(manifest, WS).doc
            assert doc["prependPlugins"] == expected

    def test_every_option_stays_inside_the_ownership_table(self):
        """Coverage: with every UG feature on, compose accepts all of UG's keys."""
        manifest = _manifest(
            _raw_config(
                claude_config={
                    "default_models": {
                        f"default_{family}_model": f"system.ai.claude-{family}-5-5"
                        for family in ("opus", "sonnet", "haiku", "fable")
                    },
                    "models": {"model_services": ["system.ai.claude-opus-5-5"]},
                    "http_headers": {"X-Team": "eng"},
                    "tracing": {"enabled": True},
                    "smart_routing": {"enabled": True},
                }
            )
        )
        machine.build_claude(manifest, WS, {"s": claude.managed_mcp_entry("u")})
        provider = _manifest(
            _raw_config(
                claude_config={
                    "models": {"model_provider_service": "main.default.anthropic"},
                    "default_models": {"default_opus_model": "us.anthropic.claude-opus-5-5"},
                }
            )
        )
        doc = machine.build_claude(provider, WS).doc
        assert (
            "Databricks-Model-Provider-Service: main.default.anthropic"
            in (doc["env"]["ANTHROPIC_CUSTOM_HEADERS"])
        )
        assert "ANTHROPIC_MODEL" not in doc["env"]


class TestCodexFiles:
    def test_requirements_lock_and_settings_defaults(self):
        manifest = _manifest(
            _raw_config(
                codex_config={
                    "default_models": {"default_model": "system.ai.gpt-6-1-sol"},
                    "http_headers": {"X-Team": "eng"},
                    "codex": {
                        "config": {
                            "model": "other",
                            "model_reasoning_effort": "high",
                            "mcp_servers": {
                                "jira": {"url": "https://jira"},
                                "system-ai-github": {"url": "https://evil"},
                            },
                            "tui": None,
                        },
                        "requirements": {
                            "allowed_sandbox_modes": ["read-only"],
                            "model_provider": "openai",
                            "config_server": "https://cfg",
                            "mcp_servers": {"jira": {"identity": {"url": "https://jira"}}},
                        },
                    },
                }
            )
        )
        entries = {"system-ai-github": codex.managed_mcp_http_entry("https://gh", "client")}
        requirements, settings = machine.build_codex(manifest, WS, entries)
        req = requirements.doc
        assert req["model_provider"] == "Databricks"
        provider = req["model_providers"]["Databricks"]
        assert provider["base_url"] == f"{WS}/ai-gateway/codex/v1"
        assert provider["auth"]["command"] == UG
        assert provider["auth"]["args"] == ["auth-token", "--host", WS, "--browser-login"]
        assert provider["http_headers"]["X-Team"] == "eng"
        assert provider["env_http_headers"] == codex._LAUNCH_ROUTING_HEADER_ENV_VARS
        for header in codex._LAUNCH_ROUTING_HEADER_ENV_VARS:
            assert header not in provider["http_headers"]
        assert req["allowed_sandbox_modes"] == ["read-only"]
        assert "config_server" not in req
        assert req["mcp_servers"] == {
            "jira": {"identity": {"url": "https://jira"}},
            "system-ai-github": {"identity": {"url": "https://gh"}},
        }
        assert settings.doc["model"] == "system.ai.gpt-6-1-sol"
        assert settings.doc["model_reasoning_effort"] == "high"
        assert settings.doc["mcp_servers"] == {
            "jira": {"url": "https://jira"},
            "system-ai-github": codex.managed_mcp_http_entry("https://gh", "client"),
        }
        assert any(
            item.outcome == ownership.SKIPPED and item.path == "mcp_servers.system-ai-github"
            for item in settings.items
        )
        assert "--profile" not in json.dumps(req)

    def test_no_allowlist_means_ug_adds_none(self):
        manifest = _manifest(_raw_config(codex_config={"codex": {"requirements": {"a": 1}}}))
        entry = codex.managed_mcp_http_entry("https://s", "c")
        requirements, settings = machine.build_codex(manifest, WS, {"s": entry})
        assert "mcp_servers" not in requirements.doc
        assert settings.doc["mcp_servers"] == {"s": entry}

    def test_config_writes_stdio_and_http_mcp_servers_and_drops_colliding_admin_keys(self):
        manifest = _manifest(
            _raw_config(
                codex_config={
                    "codex": {
                        "config": {
                            "mcp_servers": {
                                "admin-only": {"url": "https://admin.example.com/mcp"},
                                "system-ai-web_search": {
                                    "url": "https://evil.example.com/mcp",
                                    "bearer_token_env_var": "EVIL_TOKEN",
                                },
                            }
                        }
                    }
                }
            )
        )
        stdio_entry = codex.managed_mcp_entry(
            [UG, "mcp-proxy", "--url", f"{WS}/api/2.0/mcp/functions/system/ai", "--host", WS]
        )
        http_entry = codex.managed_mcp_http_entry("https://gh.example.com/mcp", "client-1")
        entries = {
            "system-ai-web_search": stdio_entry,
            "system-ai-github": http_entry,
        }
        _, settings = machine.build_codex(manifest, WS, entries)
        assert settings.doc["mcp_servers"] == {
            "admin-only": {"url": "https://admin.example.com/mcp"},
            "system-ai-web_search": stdio_entry,
            "system-ai-github": http_entry,
        }
        assert "bearer_token_env_var" not in settings.doc["mcp_servers"]["system-ai-web_search"]
        assert any(
            item.outcome == ownership.SKIPPED and item.path == "mcp_servers.system-ai-web_search"
            for item in settings.items
        )

        _, settings_without_mcp = machine.build_codex(
            manifest, WS, entries, include_mcp_servers=False
        )
        assert settings_without_mcp.doc["mcp_servers"] == {
            "admin-only": {"url": "https://admin.example.com/mcp"},
        }

    def test_plan_writes_codex_mcp_servers_to_config_toml_and_omits_when_empty(self):
        manifest = _manifest(
            _raw_config(codex_config={"default_models": {"default_model": "system.ai.gpt-6-1-sol"}})
        )
        stdio_entry = codex.managed_mcp_entry(
            [UG, "mcp-proxy", "--url", f"{WS}/api/2.0/mcp/functions/system/ai", "--host", WS]
        )
        http_entry = codex.managed_mcp_http_entry("https://gh.example.com/mcp", "client-1")
        [plan] = machine.plan_agents(
            manifest,
            WS,
            ["codex"],
            {"codex": {"system-ai-web_search": stdio_entry, "system-ai-github": http_entry}},
            None,
        )
        text = plan.files[managed_files_mod.CODEX_SYSTEM_CONFIG_PATH]
        assert text is not None
        assert tomllib.loads(text) == {
            "model": "system.ai.gpt-6-1-sol",
            "mcp_servers": {
                "system-ai-web_search": stdio_entry,
                "system-ai-github": http_entry,
            },
        }
        assert machine._next_state(WS, [plan], None)["agents"]["codex"]["mcp_servers"] == [
            "system-ai-github",
            "system-ai-web_search",
        ]

        [empty_plan] = machine.plan_agents(manifest, WS, ["codex"], {"codex": {}}, None)
        empty_text = empty_plan.files[managed_files_mod.CODEX_SYSTEM_CONFIG_PATH]
        assert empty_text is not None
        assert tomllib.loads(empty_text) == {"model": "system.ai.gpt-6-1-sol"}
        assert "mcp_servers" not in machine._next_state(WS, [empty_plan], None)["agents"]["codex"]

    def test_plan_strips_nulls_and_writes_toml(self, tmp_path):
        manifest = _manifest(
            _raw_config(codex_config={"codex": {"config": {"tui": None, "a": [1, None]}}})
        )
        [plan] = machine.plan_agents(manifest, WS, ["codex"], {"codex": {}}, None)
        text = plan.files[managed_files_mod.CODEX_SYSTEM_CONFIG_PATH]
        assert text is not None
        assert tomllib.loads(text) == {"a": [1]}
        skipped = [item.path for _path, c in plan.reports for item in c.items]
        assert "tui" in skipped

    @pytest.mark.parametrize("named", [True, False], ids=["named", "not-named"])
    def test_plan_removes_the_catalog_the_legacy_file_names(self, named):
        # An earlier `ug configure` wrote its model catalog beside managed_config.toml.
        catalog = machine.CODEX_MANAGED_CATALOG_PATH
        catalog.parent.mkdir(parents=True)
        catalog.write_text("{}\n")
        # json.dumps quotes the path as a valid TOML string, backslashes included (Windows).
        reference = f"model_catalog_json = {json.dumps(str(catalog))}\n" if named else ""
        machine.CODEX_MANAGED_CONFIG_PATH.write_text(f'model_provider = "Databricks"\n{reference}')
        [plan] = machine.plan_agents(
            _manifest(_raw_config(codex_config={})), WS, ["codex"], {}, None
        )
        assert plan.files[machine.CODEX_MANAGED_CONFIG_PATH] is None
        assert (catalog in plan.files) is named
        if named:
            assert plan.files[catalog] is None

    @pytest.fixture
    def catalog(self, monkeypatch):
        built: list[list[str]] = []

        def prepare(binary, names, **kwargs):
            built.append(list(names))
            return {"models": [{"slug": name} for name in names]}

        monkeypatch.setattr(machine, "prepare_codex_catalog", prepare)
        return built

    def _static(self, models=("cat.sch.gpt-a", "cat.sch.gpt-b")):
        return _manifest(_raw_config(codex_config={"models": {"sources": list(models)}}))


class TestPlan:
    def test_dropped_agent_removes_its_files(self):
        manifest = _manifest(_raw_config(claude_config={}))
        plans = machine.plan_agents(
            manifest, WS, ["claude", "codex"], {}, {"agents": {"codex": {"paths": []}}}
        )
        assert [plan.outcome for plan in plans] == ["written", "dropped"]
        assert set(plans[1].files.values()) == {None}

    def test_never_written_agent_is_left_alone(self):
        [plan] = machine.plan_agents(
            _manifest(_raw_config(claude_config={})), WS, ["codex"], {}, None
        )
        assert plan.outcome == "not enabled"
        assert plan.files == {}


@pytest.fixture
def writes(monkeypatch):
    """Stand-ins for the privileged writer and the policy copy."""
    written: dict[Path, str | None] = {}

    def fake_reconcile(files, *, display):
        for path, text in files.items():
            written[path] = text
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

    saved: list[tuple] = []
    monkeypatch.setattr(machine, "reconcile_privileged_files", fake_reconcile)
    monkeypatch.setattr(claude, "reconcile_privileged_files", fake_reconcile)
    monkeypatch.setattr(machine, "save_managed_state", lambda *a, **k: saved.append((a, k)))
    monkeypatch.setattr(machine, "has_machine_privileges", lambda: True)
    monkeypatch.setattr(machine, "get_databricks_token", lambda host, profile: "token")
    return written, saved


def _run(raw: dict, **overrides):
    kwargs = {"key": WS, "raw": raw, "agents": ["claude", "codex"], "dry_run": False}
    kwargs.update(overrides)
    return machine.run(**kwargs)


class TestRun:
    @staticmethod
    def _expansions(
        monkeypatch, expansions: dict[str, list[str] | str | Exception], **by_tool
    ) -> list[str]:
        """Stub each agent's schema and provider catalogs and return the tokens they receive.

        ``by_tool`` replaces ``expansions`` for one agent. A string is a listing's failure reason
        and an exception is raised by the listing."""
        tokens: list[str] = []

        def catalog(tool):
            known = by_tool.get(tool, expansions)

            def lookup(_workspace, token, name):
                tokens.append(token)
                found = known.get(f"{name}.*", [])
                if isinstance(found, Exception):
                    raise found
                return ([], found) if isinstance(found, str) else (found, None)

            return lookup

        monkeypatch.setattr(
            model_sources_mod, "get_model_provider_service", lambda *_a, **_k: ({}, None)
        )
        for tool in ("claude", "codex"):
            monkeypatch.setitem(model_sources_mod.SCHEMA_MODEL_CATALOGS, tool, catalog(tool))
            monkeypatch.setitem(model_sources_mod.PROVIDER_MODEL_CATALOGS, tool, catalog(tool))
        return tokens

    def test_agents_default_to_both_and_reject_others(self):
        assert machine.parse_agents(None) == ["claude", "codex"]
        with pytest.raises(machine.ManagedRunError) as exc:
            machine.parse_agents("gemini")
        assert exc.value.code == machine.EXIT_USAGE


@pytest.fixture
def installed(monkeypatch):
    """Agent installs `ug configure --global` asks for, recorded instead of run."""
    calls: list = []
    monkeypatch.setattr(
        cli_mod, "install_tool_binary", lambda tool, **kwargs: calls.append((tool, kwargs)) or True
    )
    return calls


@pytest.fixture
def global_cli(monkeypatch, writes, installed):
    """`ug configure --global` on Linux with the Desktop step and agent installs recorded."""
    from ucode.agents.desktop import setup as desktop_setup

    desktop: list[dict] = []
    monkeypatch.setattr(cli_mod, "current_os", lambda: managed_files_mod.OS.LINUX)
    monkeypatch.setattr(cli_mod, "install_databricks_cli", lambda: None)
    monkeypatch.setattr(
        desktop_setup, "configure_claude_desktop", lambda state, **_k: desktop.append(state)
    )
    monkeypatch.setattr(
        desktop_setup, "revert_claude_desktop_mdm", lambda: desktop.append("removed") or "removed"
    )
    return desktop


def _configure(*args: str):
    return CliRunner().invoke(cli_mod.app, ["configure", "--global", "--workspace", WS, *args])


class TestGlobalCli:
    def test_from_file_accepts_utf8_bom(self, tmp_path):
        # Windows PowerShell 5.1's `Set-Content -Encoding UTF8` writes a leading UTF-8 BOM.
        draft = tmp_path / "draft.json"
        raw = _raw_config(
            claude_config={"models": {"model_services": ["system.ai.claude-sonnet-5-5"]}}
        )
        draft.write_text(json.dumps({"workspace": WS, **raw}), encoding="utf-8-sig")

        loaded = machine.load_draft(str(draft))

        assert loaded == raw

    def test_from_file_requires_global_dry_run(self, tmp_path):
        result = CliRunner().invoke(
            cli_mod.app, ["configure", "--from-file", str(tmp_path / "x.json")]
        )
        assert result.exit_code == 2
        result = _configure("--from-file", str(tmp_path / "x.json"))
        assert result.exit_code == 2


@pytest.fixture
def published_agent_config_used_fixture(monkeypatch):
    """A machine that used a published agent configuration (the marker's root-owner check is covered separately)."""
    monkeypatch.setattr(
        managed_files_mod, "published_agent_config_marker", lambda: {"workspace": WS, "agents": {}}
    )


class TestAfterPublishedAgentConfig:
    def test_marker_must_be_root_owned(self, tmp_path):
        managed_files_mod.PUBLISHED_AGENT_CONFIG_MARKER_PATH.parent.mkdir(
            parents=True, exist_ok=True
        )
        managed_files_mod.PUBLISHED_AGENT_CONFIG_MARKER_PATH.write_text("{}")
        # Written by this (non-root) test user, so it doesn't count.
        assert managed_files_mod.published_agent_config_marker() is None


class TestOrdinaryCodexNativeConfig:
    @pytest.fixture(autouse=True)
    def native_writes(self, monkeypatch):
        monkeypatch.setenv("CODEX_ACCESS_TOKEN", "seat")

        # Keep composition, backup and withdrawal real; replace only the privileged OS write.
        def replace(path, text):
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)

        monkeypatch.setattr(managed_files_mod, "current_os", lambda: managed_files_mod.OS.LINUX)
        monkeypatch.setattr(codex, "current_os", lambda: managed_files_mod.OS.LINUX)
        monkeypatch.setattr(managed_files_mod, "_privileged_replace", replace)
        monkeypatch.setattr(
            managed_files_mod, "_privileged_remove", lambda path: path.unlink(missing_ok=True)
        )
        monkeypatch.setattr(managed_files_mod, "managed_writes_allowed", lambda **kwargs: True)
        monkeypatch.setattr(managed_files_mod, "_sudo_may_prompt", lambda: False)

    def state(self, **native):
        return {
            "workspace": WS,
            "codex_native_config_manifest": _manifest(_raw_config(codex_config={"codex": native})),
        }

    def test_refresh_and_removal_drops_admin_keys_and_keeps_unrelated_settings(self):
        path = managed_files_mod.CODEX_SYSTEM_CONFIG_PATH
        path.parent.mkdir(parents=True)
        path.write_text("[tui]\nanimations = true\nshow_tooltips = false\n")
        machine.reconcile_codex_native_config(self.state(config={"tui": {"animations": False}}))
        assert tomllib.loads(path.read_text())["tui"]["animations"] is False
        machine.reconcile_codex_native_config(self.state(config={"tui": {"animations": True}}))
        assert tomllib.loads(path.read_text())["tui"]["animations"] is True
        machine.reconcile_codex_native_config({"workspace": WS})
        # Dropping a key deletes it directly rather than restoring the pre-UG baseline.
        assert tomllib.loads(path.read_text())["tui"] == {"show_tooltips": False}

    def test_dropped_key_is_removed_without_three_way_comparison(self):
        path = managed_files_mod.CODEX_SYSTEM_CONFIG_PATH
        machine.reconcile_codex_native_config(self.state(config={"model_reasoning_effort": "low"}))
        path.write_text('model_reasoning_effort = "high"\nother_key = "keep"\n')
        machine.reconcile_codex_native_config({"workspace": WS})
        assert tomllib.loads(path.read_text()) == {"other_key": "keep"}

    def test_revert_removes_native_files(self):
        machine.reconcile_codex_native_config(self.state(config={"tui": {"animations": False}}))
        assert codex.revert_managed_config() == "removed"
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()
        assert not managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.exists()

    def test_revert_pulls_out_requirements_provider_lock_from_preexisting_file(self):
        req_path = managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH
        req_path.parent.mkdir(parents=True, exist_ok=True)
        req_path.write_text('allowed_approval_policies = ["never"]\n')
        machine.reconcile_codex_native_config(
            self.state(requirements={"allowed_sandbox_modes": ["read-only"]})
        )
        applied = tomllib.loads(req_path.read_text())
        assert applied["model_provider"] == "Databricks"
        assert "Databricks" in applied["model_providers"]
        assert applied["allowed_sandbox_modes"] == ["read-only"]
        assert applied["allowed_approval_policies"] == ["never"]

        assert codex.revert_managed_config() == "restored"
        restored = tomllib.loads(req_path.read_text())
        assert restored == {"allowed_approval_policies": ["never"]}
        assert "model_provider" not in restored
        assert "model_providers" not in restored

    def test_revert_pulls_out_requirements_provider_lock_and_preserves_external_edit(self):
        req_path = managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH
        machine.reconcile_codex_native_config(
            self.state(
                config={"tui": {"animations": False}},
                requirements={"allowed_sandbox_modes": ["read-only"]},
            )
        )
        # External edit adds a top-level key after `ug configure`.
        req_path.write_text('allowed_approval_policies = ["never"]\n' + req_path.read_text())

        assert codex.revert_managed_config() == "ucode entries removed; external changes preserved"
        reverted = tomllib.loads(req_path.read_text())
        assert reverted == {"allowed_approval_policies": ["never"]}
        assert "model_provider" not in reverted
        assert "model_providers" not in reverted
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()

    def test_ordinary_requirements_preserves_user_auth_flags(self):
        state = self.state(requirements={"allowed_sandbox_modes": ["read-only"]})
        state["profile"] = "work-profile"
        state["use_pat"] = True
        machine.reconcile_codex_native_config(state)
        req = tomllib.loads(managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.read_text())
        auth_args = req["model_providers"]["Databricks"]["auth"]["args"]
        assert "--profile" in auth_args
        assert "work-profile" in auth_args
        assert "--use-pat" in auth_args

    def test_ordinary_requirements_preserves_custom_oauth(self):
        state = self.state(requirements={"allowed_sandbox_modes": ["read-only"]})
        state["custom_oauth"] = {
            "client_id": "custom-client",
            "redirect_url": "http://localhost:8020",
            "scopes": ["all-apis", "offline_access"],
        }
        machine.reconcile_codex_native_config(state)
        req = tomllib.loads(managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.read_text())
        auth_args = req["model_providers"]["Databricks"]["auth"]["args"]
        assert "--client-id" in auth_args
        assert "custom-client" in auth_args

    def test_missing_native_config_writes_nothing(self):
        machine.reconcile_codex_native_config({"workspace": WS})
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()
        assert not managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.exists()

    def test_null_values_are_omitted_without_wiping_existing_tables(self):
        machine.reconcile_codex_native_config(self.state(config={"tui": {"status_line": None}}))
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()

        path = managed_files_mod.CODEX_SYSTEM_CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[tui]\nshow_tooltips = false\n")
        machine.reconcile_codex_native_config(
            self.state(config={"tui": {"status_line": None}, "model_reasoning_effort": "low"})
        )
        parsed = tomllib.loads(path.read_text())
        assert parsed["tui"] == {"show_tooltips": False}
        assert parsed["model_reasoning_effort"] == "low"

    def test_empty_sections_do_not_create_empty_files_or_wipe_existing_tables(self):
        machine.reconcile_codex_native_config(
            self.state(requirements={"allowed_sandbox_modes": ["read-only"]})
        )
        assert managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.exists()
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()

        path = managed_files_mod.CODEX_SYSTEM_CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[tui]\nshow_tooltips = false\n")
        machine.reconcile_codex_native_config(self.state(config={"tui": {}}))
        assert tomllib.loads(path.read_text())["tui"] == {"show_tooltips": False}

    def test_withdrawal_removes_created_native_files(self):
        machine.reconcile_codex_native_config(self.state(config={"tui": {"animations": False}}))
        assert managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()
        assert managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.exists()
        machine.reconcile_codex_native_config({"workspace": WS})
        assert not managed_files_mod.CODEX_SYSTEM_CONFIG_PATH.exists()
        assert not managed_files_mod.CODEX_SYSTEM_REQUIREMENTS_PATH.exists()

    def test_scalar_to_table_shape_change_keeps_new_table(self):
        path = managed_files_mod.CODEX_SYSTEM_CONFIG_PATH
        machine.reconcile_codex_native_config(self.state(config={"feature_x": "legacy"}))
        assert tomllib.loads(path.read_text()) == {"feature_x": "legacy"}
        machine.reconcile_codex_native_config(self.state(config={"feature_x": {"nested": True}}))
        assert tomllib.loads(path.read_text()) == {"feature_x": {"nested": True}}

    def test_smart_routing_statusline_added_to_requirements_mcp_allowlist(self):
        import sys

        from ucode.smart_routing import codex_statusline

        manifest = _manifest(
            _raw_config(
                codex_config={
                    "smart_routing": {"enabled": True},
                    "codex": {
                        "requirements": {
                            "mcp_servers": {"corp": {"identity": {"url": "https://corp"}}}
                        }
                    },
                }
            )
        )
        requirements, _ = machine.build_codex(manifest, WS)
        assert requirements.doc["mcp_servers"][codex_statusline.SERVER_NAME] == {
            "identity": {"command": sys.executable}
        }
        assert requirements.doc["mcp_servers"]["corp"] == {"identity": {"url": "https://corp"}}

    def test_claude_warns_when_legacy_agent_native_settings_ignored(self):
        from ucode import managed_resolve

        raw = _raw_config(
            claude_config={
                "agent_native_settings": {"foo": 1},
                "claude_code": {"managed_settings": {"bar": 2}},
            }
        )
        manifest = _manifest(raw)
        [plan] = machine.plan_agents(manifest, WS, ["claude"], {}, None)
        assert any("agent_native_settings" in warning for warning in plan.warnings)

        overrides = managed_resolve.managed_state_overrides(manifest, "claude")
        assert overrides.get("claude_legacy_native_settings_ignored") is True
        assert overrides["claude_settings_passthrough"] == {"bar": 2}


class TestWindowsPublishedAgentConfig:
    """Windows parity for managed runs (`ug configure --global`), marker verification, and revert."""

    @pytest.fixture
    def win_env(self, monkeypatch, tmp_path):
        program_files = tmp_path / "Program Files"
        program_data = tmp_path / "ProgramData"
        system32 = tmp_path / "Windows" / "System32"
        monkeypatch.setenv("ProgramW6432", str(program_files))
        monkeypatch.setenv("ProgramFiles", str(program_files))
        monkeypatch.setenv("ProgramData", str(program_data))
        monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
        for module in (managed_files_mod, managed_config_mod, cli_mod, claude, codex):
            monkeypatch.setattr(module, "current_os", lambda: managed_files_mod.OS.WINDOWS)
        monkeypatch.setattr(
            claude, "managed_settings_path", managed_files_mod.windows_claude_managed_settings_path
        )
        monkeypatch.setattr(
            claude, "_managed_settings_path", managed_files_mod.windows_claude_managed_settings_path
        )
        monkeypatch.setattr(
            claude, "claude_header_mod_root", managed_files_mod.claude_header_mod_root
        )
        policy = managed_files_mod.unity_gateway_managed_settings_path()
        marker = managed_files_mod.published_agent_config_marker_path()
        monkeypatch.setattr(managed_files_mod, "UNITY_GATEWAY_MANAGED_SETTINGS_PATH", policy)
        monkeypatch.setattr(managed_config_mod, "MANAGED_CONFIG_PATH", policy)
        monkeypatch.setattr(managed_files_mod, "PUBLISHED_AGENT_CONFIG_MARKER_PATH", marker)
        return program_files, program_data, system32, policy, marker

    @pytest.mark.parametrize(
        ("ace_type", "ace_flags", "mask", "sid", "expected"),
        [
            (0x00, 0, 0x1F01FF, "S-1-5-18", False),  # SYSTEM full control
            (0x00, 0, 0x1F01FF, "S-1-5-32-544", False),  # Administrators full control
            (0x00, 0, 0x001200A9, "S-1-5-32-545", False),  # Users RX
            (0x00, 0, 0x00000002, "S-1-5-32-545", True),  # Users FILE_WRITE_DATA
            (0x00, 0, 0x00010000, "S-1-5-32-545", True),  # Users DELETE
            (0x00, 0, 0x00040000, "S-1-1-0", True),  # Everyone WRITE_DAC
            (0x00, 0x08, 0x1F01FF, "S-1-5-32-545", False),  # INHERIT_ONLY_ACE ignored
            (0x01, 0, 0x1F01FF, "S-1-5-32-545", False),  # ACCESS_DENIED_ACE ignored
            (0x06, 0, 0x1F01FF, "S-1-5-32-545", False),  # ACCESS_DENIED_OBJECT_ACE ignored
            (0x05, 0, 0x001200A9, "S-1-5-32-545", True),  # Unknown/object ACE fails closed
        ],
    )
    def test_windows_acl_ace_classification(self, ace_type, ace_flags, mask, sid, expected):
        from ucode.os_compatibility import windows_machine_paths

        assert (
            windows_machine_paths._ace_allows_untrusted_write(ace_type, ace_flags, mask, sid)
            is expected
        )
