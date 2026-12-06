"""Tests for databricks.py — pure helpers and URL builders that don't hit the network."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import ucode.databricks as db_mod
from ucode.databricks import (
    _format_subprocess_result,
    _parse_databricks_cli_version,
    _scrub_databrickscfg,
    _scrub_json,
    build_auth_shell_command,
    build_auth_token_argv,
    build_databricks_cli_env,
    build_opencode_base_urls,
    build_otel_headers_argv,
    build_otel_headers_shell_command,
    build_otel_traces_endpoint,
    build_shared_base_urls,
    build_skills_mcp_url,
    build_tool_base_url,
    classify_model_family,
    clear_databricks_cli_cache,
    workspace_hostname,
    workspace_origin,
)

WS = "https://example.databricks.com"
WS_HOST = "example.databricks.com"


class _FakeResponse:
    """Minimal urlopen context manager returning a JSON body, or raw bytes as given."""

    status = 200

    def __init__(self, payload: dict | bytes):
        self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def _write_fake_executable(directory: Path, name: str, python_body: str) -> str:
    """Write a python-backed fake CLI (a `.cmd` shim on Windows) and return the path to invoke."""
    script = directory / f"{name}.py"
    script.write_text("import json, os, sys\nfrom pathlib import Path\n" + python_body)
    if os.name == "nt":
        shim = directory / f"{name}.cmd"
        shim.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        return str(shim)
    wrapper = directory / name
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    wrapper.chmod(0o755)
    return str(wrapper)


class TestWorkspaceHostname:
    def test_extracts_hostname(self):
        assert workspace_hostname(WS) == "example.databricks.com"

    def test_handles_path(self):
        assert (
            workspace_hostname("https://foo.azuredatabricks.net/some/path")
            == "foo.azuredatabricks.net"
        )

    def test_invalid_url_raises(self):
        with pytest.raises((RuntimeError, ValueError)):
            workspace_hostname("")

    def test_origin_preserves_explicit_scheme_and_port(self):
        assert workspace_origin("http://127.0.0.1:54321/path") == "http://127.0.0.1:54321"


class _FakeResponseWithHeaders(_FakeResponse):
    def __init__(self, payload: dict, headers: dict):
        super().__init__(payload)
        self.headers = headers


class TestWorkspaceOrgId:
    def _stub_response(self, monkeypatch, headers: dict) -> None:
        monkeypatch.setattr(
            db_mod,
            "_http_open",
            lambda request, timeout=None: _FakeResponseWithHeaders({"ok": True}, headers),
        )

    def test_absent_until_a_response_reveals_it(self):
        assert db_mod.workspace_org_id(WS) is None


class TestBuildDatabricksCliEnv:
    def test_sets_databricks_host(self):
        env = build_databricks_cli_env(WS)
        assert env["DATABRICKS_HOST"] == WS


class TestBuildToolBaseUrl:
    def test_codex(self):
        url = build_tool_base_url("codex", WS)
        assert url == f"{WS}/ai-gateway/codex/v1"

    def test_claude(self):
        url = build_tool_base_url("claude", WS)
        assert url == f"{WS}/ai-gateway/anthropic"

    def test_gemini(self):
        url = build_tool_base_url("gemini", WS)
        assert url == f"{WS}/ai-gateway/gemini"

    def test_opencode_raises(self):
        with pytest.raises(RuntimeError, match="multiple base URLs"):
            build_tool_base_url("opencode", WS)

    def test_unsupported_tool_raises(self):
        with pytest.raises(RuntimeError, match="Unsupported"):
            build_tool_base_url("unknown", WS)


class TestBuildOtelTracesEndpoint:
    def test_appends_full_traces_path(self):
        assert build_otel_traces_endpoint(WS) == f"{WS}/ai-gateway/otel/v1/traces"

    def test_strips_trailing_slash(self):
        assert build_otel_traces_endpoint(WS + "/") == f"{WS}/ai-gateway/otel/v1/traces"


class TestBuildOpencodeBaseUrls:
    def test_returns_anthropic_gemini_and_oss(self):
        urls = build_opencode_base_urls(WS)
        assert urls["anthropic"] == f"{WS}/ai-gateway/anthropic/v1"
        assert urls["gemini"] == f"{WS}/ai-gateway/gemini/v1beta"
        assert urls["oss"] == f"{WS}/ai-gateway/mlflow/v1"


class TestBuildSharedBaseUrls:
    def test_contains_all_tools(self):
        urls = build_shared_base_urls(WS)
        assert "codex" in urls
        assert "claude" in urls
        assert "gemini" in urls
        assert "opencode" in urls

    def test_opencode_is_dict(self):
        urls = build_shared_base_urls(WS)
        assert isinstance(urls["opencode"], dict)

    def test_codex_url_format(self):
        urls = build_shared_base_urls(WS)
        assert urls["codex"] == f"{WS}/ai-gateway/codex/v1"


class TestBuildSkillsMcpUrl:
    def test_empty_locations_returns_bare_route(self):
        assert build_skills_mcp_url(WS, []) == f"{WS}/ai-gateway/skills/"

    def test_single_location_appends_schema_query(self):
        assert build_skills_mcp_url(WS, ["main.default"]) == (
            f"{WS}/ai-gateway/skills/?schema=main.default"
        )

    def test_multiple_locations_preserve_order(self):
        assert build_skills_mcp_url(WS, ["a.b", "c.d"]) == (
            f"{WS}/ai-gateway/skills/?schema=a.b&schema=c.d"
        )


def _model_service(model_id: str) -> dict:
    """A model-services entry whose `name` strips to `model_id`."""
    return {"name": f"model-services/{model_id}"}


class TestModelTokenLimits:
    def test_glm_is_capped(self):
        assert db_mod.model_token_limits("system.ai.glm-5-2") == {
            "context": 200_000,
            "output": 25_000,
        }

    def test_glm_matches_any_version(self):
        assert db_mod.model_token_limits("system.ai.glm-4-6-flash") == {
            "context": 200_000,
            "output": 25_000,
        }

    def test_uncapped_model_returns_none(self):
        assert db_mod.model_token_limits("system.ai.kimi-k2-7-code") is None


class TestListModelProviderServices:
    _PAYLOAD = {
        "model_provider_services": [
            {
                "name": "model-provider-services/main.schema1.anthropic-svc",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_ANTHROPIC",
                    "allow_all_targets": True,
                },
            },
            {
                "name": "model-provider-services/main.schema1.claude-max-svc",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_ANTHROPIC",
                    "anthropic": {"relayed": {}},
                    "allow_all_targets": True,
                },
            },
            {
                "name": "model-provider-services/main.schema1.openai-svc",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_OPENAI",
                    "allow_all_targets": True,
                },
            },
            {
                "name": "model-provider-services/main.schema2.bedrock-svc",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_AMAZON_BEDROCK",
                    "allow_all_targets": False,
                    "targets": [
                        {
                            "model": "us.anthropic.claude-sonnet-4-6",
                            "native_api_types": ["anthropic/v1/messages"],
                        },
                        {"model": "global.anthropic.claude-opus-4-8"},
                    ],
                },
            },
            {
                "name": "model-provider-services/main.schema2.bedrock-titan-svc",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_AMAZON_BEDROCK",
                    "targets": [{"model": "amazon.titan-text-express-v1"}],
                },
            },
        ]
    }

    def test_flags_relayed_openai(self):
        entry = db_mod._provider_service_entry(
            {
                "name": "model-provider-services/main.s.chatgpt",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_OPENAI",
                    "openai": {"relayed": {}},
                },
            }
        )
        assert entry["relayed"] is True
        assert entry["provider_type"] == "openai"

    def test_flags_relayed_github_copilot(self):
        entry = db_mod._provider_service_entry(
            {
                "name": "model-provider-services/main.s.copilot-seats",
                "config": {
                    "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_GITHUB_COPILOT",
                    "github_copilot": {"relayed": {}},
                    "targets": [{"model": "claude-sonnet-5.5"}],
                },
            }
        )
        assert entry["relayed"] is True
        assert entry["provider_type"] == "github_copilot"
        assert entry["targets"] == ["claude-sonnet-5.5"]


class TestMapClaudeFamilyModels:
    def test_maps_families(self):
        models = db_mod.map_claude_family_models(
            [
                "us.anthropic.claude-sonnet-4-6",
                "global.anthropic.claude-opus-4-8",
                "anthropic.claude-haiku-4-5",
                "amazon.titan-text-express-v1",
            ]
        )
        assert models == {
            "sonnet": "us.anthropic.claude-sonnet-4-6",
            "opus": "global.anthropic.claude-opus-4-8",
            "haiku": "anthropic.claude-haiku-4-5",
        }

    def test_prefers_highest_version(self):
        models = db_mod.map_claude_family_models(
            ["us.anthropic.claude-sonnet-4-5", "us.anthropic.claude-sonnet-4-6"]
        )
        assert models["sonnet"] == "us.anthropic.claude-sonnet-4-6"

    def test_region_tie_break_prefers_global(self):
        models = db_mod.map_claude_family_models(
            [
                "us.anthropic.claude-opus-4-8",
                "global.anthropic.claude-opus-4-8",
                "eu.anthropic.claude-opus-4-8",
            ]
        )
        assert models["opus"] == "global.anthropic.claude-opus-4-8"

    def test_maps_canonical_anthropic_ids(self):
        # An Anthropic service publishes canonical ids (no region prefix); the same mapper groups
        # them by family and picks the highest version, so per-family pinning works there too.
        models = db_mod.map_claude_family_models(
            ["claude-sonnet-5", "claude-haiku-4-5", "claude-opus-4-8"]
        )
        assert models == {
            "sonnet": "claude-sonnet-5",
            "haiku": "claude-haiku-4-5",
            "opus": "claude-opus-4-8",
        }

    def test_empty_when_no_claude(self):
        assert db_mod.map_claude_family_models(["amazon.titan-text-express-v1"]) == {}


class TestMaybeAddGpt1mSuffix:
    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("system.ai.gpt-5-6-sol", "system.ai.gpt-5-6-sol[1m]"),
            ("databricks-gpt-6-astra", "databricks-gpt-6-astra[1m]"),
            (
                "anthropic-aigw-12e8d1ee-system.ai.gpt-5-6-sol",
                "anthropic-aigw-12e8d1ee-system.ai.gpt-5-6-sol[1m]",
            ),
            ("system.ai.gpt-5-6-sol[1m]", "system.ai.gpt-5-6-sol[1m]"),
            ("system.ai.gpt-5-6-sol[200k]", "system.ai.gpt-5-6-sol[200k]"),
            ("system.ai.gpt-5-5", "system.ai.gpt-5-5[1m]"),
            ("system.ai.gpt-5-4-nano", "system.ai.gpt-5-4-nano[1m]"),
            ("gpt-4.1", "gpt-4.1[1m]"),
            ("system.ai.gpt-oss-120b", "system.ai.gpt-oss-120b"),
            ("system.ai.claude-opus-4-8", "system.ai.claude-opus-4-8"),
        ],
    )
    def test_adds_hint_to_versioned_gpt_ids_only(self, model, expected):
        assert db_mod.maybe_add_gpt_1m_suffix(model) == expected


class TestResolveProviderLaunchModel:
    def test_defaults_to_sonnet_when_offered(self):
        # No --model: pin sonnet (Claude Code's own default tier) when the service allows it.
        models = {
            "opus": "claude-opus-4-8",
            "sonnet": "claude-sonnet-5",
            "haiku": "claude-haiku-4-5",
        }
        assert db_mod.resolve_provider_launch_model(None, models) == "claude-sonnet-5"

    def test_falls_back_to_opus_when_no_sonnet(self):
        # Sonnet not offered: pin the next preferred allowed tier (opus) rather than the default.
        models = {"opus": "claude-opus-4-8", "haiku": "claude-haiku-4-5"}
        assert db_mod.resolve_provider_launch_model(None, models) == "claude-opus-4-8"

    def test_falls_back_to_haiku_when_only_haiku(self):
        assert db_mod.resolve_provider_launch_model(None, {"haiku": "claude-haiku-4-5"}) == (
            "claude-haiku-4-5"
        )

    def test_family_alias_resolves_to_declared_target(self):
        models = {"sonnet": "claude-sonnet-5", "haiku": "claude-haiku-4-5"}
        assert db_mod.resolve_provider_launch_model("haiku", models) == "claude-haiku-4-5"

    def test_family_alias_not_offered_raises_with_available_list(self):
        models = {"sonnet": "claude-sonnet-5", "haiku": "claude-haiku-4-5"}
        with pytest.raises(RuntimeError, match="does not offer a 'opus' model.*haiku, sonnet"):
            db_mod.resolve_provider_launch_model("opus", models)

    def test_raw_target_id_is_trusted(self):
        # A non-family value is a raw target the user knows the service allows; pass it through.
        models = {"sonnet": "claude-sonnet-5"}
        assert db_mod.resolve_provider_launch_model("claude-3-7-sonnet", models) == (
            "claude-3-7-sonnet"
        )

    def test_custom_default_does_not_invent_a_family(self):
        with pytest.raises(
            RuntimeError, match="does not offer a 'sonnet' model.*available families: none"
        ):
            db_mod.resolve_provider_launch_model("sonnet", {"default": "team-coding"})

    def test_no_models_and_no_override_is_none(self):
        assert db_mod.resolve_provider_launch_model(None, {}) is None


class TestResolveProviderService:
    _PAYLOAD = TestListModelProviderServices._PAYLOAD

    def _patch(self, monkeypatch):
        monkeypatch.setattr(
            db_mod, "_http_get_json", lambda url, token, **kwargs: (self._PAYLOAD, None)
        )

    def test_copilots_supported_list_leaves_out_github_copilot(self):
        error = db_mod._provider_service_unusable_reason(
            "copilot", {"provider_type": "gemini_enterprise"}, "main.a.gemini"
        )
        assert error is not None and "(supported: anthropic," in error
        assert "github_copilot" not in error


@pytest.mark.parametrize(
    ("model", "name"),
    [
        ("system.ai.claude-sonnet-4-6", "claude-sonnet-4-6"),
        ("System.AI.Claude-Opus-4-7[1m]", "claude-opus-4-7"),
        ("us.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-sonnet-4-5-20250929-v1:0"),
        ("anthropic.claude-opus-4-8", "claude-opus-4-8"),
        ("databricks-claude-sonnet-4-6", "claude-sonnet-4-6"),
        ("main.ucode.claude_haiku", "claude_haiku"),
        ("gpt-5.5", "gpt-5.5"),
        ("main.default.gpt-5.5", "gpt-5.5"),
        ("main.default.lilly-personal-anthropic.claude-haiku-5-5", "claude-haiku-5-5"),
        ("main.default.lill-oai.gpt-6.1-sol", "gpt-6.1-sol"),
        ("main.default.lill-oai.gpt-6.1-terra", "gpt-6.1-terra"),
        ("system.ai.claude-opus-4-7[foo.bar]", "claude-opus-4-7"),
        # An Azure deployment names its region with a slash.
        ("eu/gpt-5.6-luna", "gpt-5.6-luna"),
        ("us/gpt-4o-mini-2024-07-18", "gpt-4o-mini-2024-07-18"),
        ("mistralai/Mistral-7B", "mistral-7b"),
        # Only the leading segment is a region; anything deeper is left alone.
        ("publishers/google/models/gemini-4", "google/models/gemini-4"),
    ],
)
def test_bare_model_name(model, name):
    assert db_mod.bare_model_name(model) == name


@pytest.mark.parametrize(
    ("tool", "provider_type"),
    [
        ("copilot", "anthropic"),
        ("copilot", "microsoft_foundry"),
    ],
)
def test_provider_targets_preserve_other_tool_combinations(tool, provider_type):
    targets = ["claude-sonnet-5-5", "gpt-5.4"]
    service = {
        "provider_type": provider_type,
        "targets": targets,
        "target_api_types": {
            "claude-sonnet-5-5": ("anthropic/v1/messages",),
            "gpt-5.4": ("openai/v1/responses",),
        },
    }

    assert db_mod.provider_targets_for_tool(tool, service) == targets


@pytest.mark.parametrize(
    "provider_type",
    ["anthropic", "amazon_bedrock", "bedrock_mantle", "microsoft_foundry", "custom"],
)
def test_claude_provider_targets_use_messages_metadata_not_names(provider_type):
    service = {
        "provider_type": provider_type,
        "targets": ["team-coding", "claude-sonnet-99", "claude-haiku-5-5", "gpt-5.4"],
        "target_api_types": {
            "team-coding": ("anthropic/v1/messages",),
            "claude-sonnet-99": ("openai/v1/responses",),
            "gpt-5.4": ("openai/v1/responses",),
        },
    }

    assert db_mod.provider_targets_for_tool("claude", service) == ["team-coding"]
    assert db_mod.service_usable_for_tool("claude", service)


@pytest.mark.parametrize(
    "provider_type",
    ["openai", "azure_openai", "microsoft_foundry", "amazon_bedrock", "bedrock_mantle", "custom"],
)
def test_codex_provider_targets_use_responses_metadata_not_names(provider_type):
    service = {
        "provider_type": provider_type,
        "targets": ["team-coding", "backup-coding", "gpt-5.4", "gpt-5-nano", "claude-sonnet-5-5"],
        "target_api_types": {
            "team-coding": ("openai/v1/responses",),
            "backup-coding": ("openai/v1/chat/completions", "openai/v1/responses"),
            "gpt-5.4": ("openai/v1/chat/completions",),
            "claude-sonnet-5-5": ("anthropic/v1/messages",),
        },
    }

    assert db_mod.provider_targets_for_tool("codex", service) == ["team-coding", "backup-coding"]
    assert db_mod.service_usable_for_tool("codex", service)


class TestServiceUsableForTool:
    @pytest.mark.parametrize(
        ("tool", "provider_type"),
        [
            ("claude", "anthropic"),
            ("claude", "microsoft_foundry"),
            ("claude", "custom"),
            ("codex", "openai"),
            ("codex", "custom"),
            ("copilot", "microsoft_foundry"),
            ("gemini", "gemini_enterprise"),
        ],
    )
    def test_empty_restricted_services_are_unusable(self, tool, provider_type):
        service = {"provider_type": provider_type, "targets": []}

        assert not db_mod.service_usable_for_tool(tool, service)
        service["allow_all_targets"] = True
        assert db_mod.service_usable_for_tool(tool, service)

    @pytest.mark.parametrize(
        ("tool", "provider_type"),
        [
            ("claude", "anthropic"),
            ("claude", "microsoft_foundry"),
            ("claude", "custom"),
            ("claude", "amazon_bedrock"),
            ("claude", "bedrock_mantle"),
            ("copilot", "amazon_bedrock"),
            ("copilot", "bedrock_mantle"),
            ("vscode", "amazon_bedrock"),
            ("vscode", "bedrock_mantle"),
        ],
    )
    def test_missing_compatible_targets_error(self, tool, provider_type):
        service = {
            "provider_type": provider_type,
            "targets": ["gpt-5.4"],
            "target_api_types": {"gpt-5.4": ("openai/v1/responses",)},
        }

        reason = db_mod._provider_service_unusable_reason(tool, service, "main.test.models")

        assert reason == (
            f"Model provider service 'main.test.models' exposes no compatible models for {tool} — "
            "add compatible targets, enable allow_all_targets, or pick a different service."
        )
        service["allow_all_targets"] = True
        assert db_mod._provider_service_unusable_reason(tool, service, "main.test.models") is None

    @pytest.mark.parametrize(
        ("targets", "target_api_types", "allow_all", "claude_usable", "codex_usable"),
        [
            (["claude-opus-5-5"], {}, False, False, False),
            (["team-coding"], {"team-coding": ("anthropic/v1/messages",)}, False, True, False),
            (["gpt-5-nano"], {"gpt-5-nano": ("openai/v1/responses",)}, False, False, True),
            (
                ["claude-sonnet-5-5"],
                {"claude-sonnet-5-5": ("openai/v1/responses",)},
                False,
                False,
                True,
            ),
            ([], {}, False, False, False),
            ([], {}, True, True, True),
        ],
    )
    def test_foundry_requires_targets_for_the_tools_api(
        self, targets, target_api_types, allow_all, claude_usable, codex_usable
    ):
        service = {
            "provider_type": "microsoft_foundry",
            "targets": targets,
            "target_api_types": target_api_types,
            "allow_all_targets": allow_all,
        }
        assert db_mod.service_usable_for_tool("claude", service) is claude_usable
        assert db_mod.service_usable_for_tool("codex", service) is codex_usable
        assert db_mod.service_usable_for_tool("copilot", service) is bool(targets or allow_all)

    def test_custom_responses_service_is_codex_only(self):
        service = {
            "provider_type": "custom",
            "targets": ["team-coding"],
            "target_api_types": {"team-coding": ("openai/v1/responses",)},
        }
        assert db_mod.service_usable_for_tool("codex", service)
        assert not db_mod.service_usable_for_tool("claude", service)
        assert not db_mod.service_usable_for_tool("copilot", service)

    def test_claude_still_rejects_azure_openai(self):
        service = {"provider_type": "azure_openai", "allow_all_targets": True}
        assert not db_mod.service_usable_for_tool("claude", service)

    def test_bedrock_allow_all_targets_usable_without_targets(self):
        service = {"provider_type": "amazon_bedrock", "targets": [], "allow_all_targets": True}
        assert db_mod.service_usable_for_tool("claude", service)

    def test_bedrock_without_claude_targets_unusable(self):
        service = {
            "provider_type": "amazon_bedrock",
            "targets": ["amazon.titan-text-express-v1"],
            "allow_all_targets": False,
        }
        assert not db_mod.service_usable_for_tool("claude", service)

    @pytest.mark.parametrize("provider_type", ["amazon_bedrock", "bedrock_mantle"])
    def test_bedrock_claude_targets_required_only_for_claude(self, provider_type):
        service = {
            "provider_type": provider_type,
            "targets": ["openai.gpt-oss-120b"],
            "target_api_types": {"openai.gpt-oss-120b": ("openai/v1/responses",)},
            "allow_all_targets": False,
        }
        assert not db_mod.service_usable_for_tool("claude", service)
        assert db_mod.service_usable_for_tool("codex", service)
        assert not db_mod.service_usable_for_tool("copilot", service)

    @pytest.mark.parametrize(
        "provider_type",
        [
            "anthropic",
            "amazon_bedrock",
            "bedrock_mantle",
            "openai",
            "azure_openai",
            "microsoft_foundry",
        ],
    )
    def test_copilot_routes_anthropic_and_openai_services(self, provider_type):
        service = {"provider_type": provider_type, "targets": [], "allow_all_targets": True}
        assert db_mod.service_usable_for_tool("copilot", service)

    @pytest.mark.parametrize("provider_type", ["gemini_enterprise", "custom"])
    def test_copilot_skips_other_provider_types(self, provider_type):
        service = {"provider_type": provider_type, "targets": [], "allow_all_targets": True}
        assert not db_mod.service_usable_for_tool("copilot", service)

    def test_openai_relay_is_codex_only(self):
        service = {
            "provider_type": "openai",
            "targets": [],
            "relayed": True,
            "allow_all_targets": True,
        }
        assert db_mod.service_usable_for_tool("codex", service)
        assert not db_mod.service_usable_for_tool("copilot", service)
        assert "ChatGPT" in db_mod._provider_service_unusable_reason("copilot", service, "svc")
        anthropic = {"provider_type": "anthropic", "targets": [], "relayed": True}
        assert not db_mod.service_usable_for_tool("codex", anthropic)

    def test_copilot_skips_a_subscription_relay(self):
        service = {
            "provider_type": "anthropic",
            "targets": [],
            "relayed": True,
            "allow_all_targets": True,
        }
        assert not db_mod.service_usable_for_tool("copilot", service)
        assert db_mod.service_usable_for_tool("claude", service)

    _COPILOT_RELAY = {
        "name": "main.s.copilot-seats",
        "provider_type": "github_copilot",
        "targets": ["claude-sonnet-5.5"],
        "relayed": True,
    }

    @pytest.mark.parametrize("tool", ["copilot", "vscode"])
    def test_github_copilot_relay_is_for_copilot_and_vscode(self, tool):
        assert db_mod.service_usable_for_tool(tool, self._COPILOT_RELAY)
        assert not db_mod.service_usable_for_tool("claude", self._COPILOT_RELAY)

    @pytest.mark.parametrize("tool", ["claude", "codex", "gemini"])
    def test_other_agents_refuse_a_github_copilot_relay(self, tool):
        reason = db_mod._provider_service_unusable_reason(tool, self._COPILOT_RELAY, "svc")
        assert reason is not None
        assert "'github_copilot' provider" in reason

    def test_github_copilot_without_a_relay_is_refused(self):
        service = {**self._COPILOT_RELAY, "relayed": False}
        reason = db_mod._provider_service_unusable_reason("copilot", service, "svc")
        assert reason is not None
        assert "doesn't relay a subscription" in reason


class TestModelProviderFeatureUnavailable:
    def test_detects_feature_not_available(self):
        reason = (
            'HTTP 400 Bad Request: {"error_code":"BAD_REQUEST",'
            '"message":"ModelProviderService feature is not available"}'
        )
        assert db_mod.is_model_provider_feature_unavailable(reason) is True

    def test_false_for_other_errors(self):
        assert db_mod.is_model_provider_feature_unavailable("HTTP 500 Server Error") is False
        assert db_mod.is_model_provider_feature_unavailable(None) is False


class TestModelVersionSortKey:
    def test_orders_newest_version_first(self):
        names = [
            "databricks-gemini-2-5-flash",
            "databricks-gemini-2-5-pro",
            "databricks-gemini-3-1-flash-lite",
            "databricks-gemini-3-1-pro",
            "databricks-gemini-3-5-flash",
            "databricks-gemini-3-flash",
            "databricks-gemini-3-pro",
        ]
        ordered = sorted(names, key=db_mod.model_version_sort_key)
        assert ordered[0] == "databricks-gemini-3-5-flash"

    def test_treats_bare_major_as_dot_zero(self):
        # 3-flash is 3.0, so 3-5-flash (3.5) must sort ahead of it.
        names = ["databricks-gemini-3-flash", "databricks-gemini-3-5-flash"]
        ordered = sorted(names, key=db_mod.model_version_sort_key)
        assert ordered == [
            "databricks-gemini-3-5-flash",
            "databricks-gemini-3-flash",
        ]

    def test_unversioned_names_sort_last_alphabetically(self):
        names = ["databricks-gemini-2-5-flash", "custom-endpoint", "another-endpoint"]
        ordered = sorted(names, key=db_mod.model_version_sort_key)
        assert ordered[0] == "databricks-gemini-2-5-flash"
        assert ordered[1:] == ["another-endpoint", "custom-endpoint"]


class TestResolvePatToken:
    def test_returns_none_without_profile(self):
        assert db_mod.resolve_pat_token(None) is None


class TestBuildAuthTokenArgv:
    def test_strips_trailing_slash_from_host(self):
        argv = build_auth_token_argv(WS + "/")
        assert "--host" in argv
        assert argv[argv.index("--host") + 1] == WS

    def test_embeds_profile_when_provided(self):
        argv = build_auth_token_argv(WS, profile="stablebox")
        assert argv[argv.index("--profile") + 1] == "stablebox"

    def test_profile_passed_as_separate_argv_element(self):
        # Metacharacters need no shell quoting — argv is never parsed by a shell.
        argv = build_auth_token_argv(WS, profile="weird name; rm -rf /")
        assert "weird name; rm -rf /" in argv

    def test_use_pat_flag(self):
        argv = build_auth_token_argv(WS, profile="DEFAULT", use_pat=True)
        assert "--use-pat" in argv
        assert argv[argv.index("--profile") + 1] == "DEFAULT"

    def test_no_use_pat_flag_by_default(self):
        assert "--use-pat" not in build_auth_token_argv(WS)


class TestBuildAuthShellCommand:
    def test_contains_workspace(self):
        cmd = build_auth_shell_command(WS)
        assert WS in cmd

    def test_is_ug_auth_token_invocation(self):
        # The persisted helper points at the `ug auth-token` executable
        # on every platform — not a POSIX `databricks ... | jq` pipeline.
        cmd = build_auth_shell_command(WS)
        assert "auth-token" in cmd
        assert "--host" in cmd
        # POSIX-only constructs that broke Windows (#116) must be gone.
        assert "jq" not in cmd
        assert "if [ -n" not in cmd

    def test_embeds_profile_when_provided(self):
        cmd = build_auth_shell_command(WS, profile="stablebox")
        assert "--profile stablebox" in cmd

    def test_quotes_profile_shell_metacharacters(self):
        cmd = build_auth_shell_command(WS, profile="weird name; rm -rf /")
        # On POSIX shlex.join quotes the value so the string form cannot be
        # interpreted as a shell injection if a tool runs it via a shell.
        if os.name != "nt":
            assert "'weird name; rm -rf /'" in cmd

    def test_use_pat_emits_flag(self):
        cmd = build_auth_shell_command(WS, profile="DEFAULT", use_pat=True)
        assert "--use-pat" in cmd
        assert "--profile DEFAULT" in cmd


class TestBuildOtelHeadersArgv:
    def test_embeds_profile_and_use_pat(self):
        argv = build_otel_headers_argv(WS + "/", profile="stablebox", use_pat=True)
        assert argv[argv.index("--host") + 1] == WS
        assert argv[argv.index("--profile") + 1] == "stablebox"
        assert "--use-pat" in argv


class TestBuildOtelHeadersShellCommand:
    def test_is_ug_otel_headers_invocation(self):
        cmd = build_otel_headers_shell_command(WS)
        assert "otel-headers" in cmd
        assert "--host" in cmd
        assert WS in cmd
        assert "jq" not in cmd

    def test_quotes_profile_shell_metacharacters(self):
        cmd = build_otel_headers_shell_command(WS, profile="weird name; rm -rf /")
        if os.name != "nt":
            assert "'weird name; rm -rf /'" in cmd


class TestFormatSubprocessResult:
    def test_suppresses_stdout_on_success(self):
        result = subprocess.CompletedProcess(
            args=["databricks", "auth", "token"],
            returncode=0,
            stdout='{"access_token": "dapi-secret-do-not-leak", "token_type": "Bearer"}',
            stderr="",
        )
        formatted = _format_subprocess_result(result)
        assert "dapi-secret-do-not-leak" not in formatted
        assert "rc=0" in formatted

    def test_includes_stdout_on_failure(self):
        result = subprocess.CompletedProcess(
            args=["databricks", "auth", "token"],
            returncode=1,
            stdout="useful diagnostic output",
            stderr="error: no matching profile",
        )
        formatted = _format_subprocess_result(result)
        assert "rc=1" in formatted
        assert "useful diagnostic output" in formatted
        assert "no matching profile" in formatted


class TestScrubDatabrickscfg:
    def test_redacts_token_value(self):
        text = "[DEFAULT]\nhost = https://example.databricks.com\ntoken = dapi-secret\n"
        scrubbed = _scrub_databrickscfg(text)
        assert "dapi-secret" not in scrubbed
        assert "token = <redacted>" in scrubbed
        assert "host = https://example.databricks.com" in scrubbed

    def test_redacts_various_secret_keys(self):
        text = (
            "[p]\n"
            "client_secret = secret-val-1\n"
            "bearer_token = secret-val-2\n"
            "api_key = secret-val-3\n"
            "password = secret-val-4\n"
            "auth_type = oauth-u2m\n"
        )
        scrubbed = _scrub_databrickscfg(text)
        for secret in ("secret-val-1", "secret-val-2", "secret-val-3", "secret-val-4"):
            assert secret not in scrubbed
        assert "auth_type = oauth-u2m" in scrubbed

    def test_preserves_comments_and_sections(self):
        text = "# comment\n[DEFAULT]\nhost = https://x\n; another comment with token = leak\n"
        scrubbed = _scrub_databrickscfg(text)
        assert "# comment" in scrubbed
        assert "[DEFAULT]" in scrubbed
        assert "; another comment with token = leak" in scrubbed

    def test_key_matching_is_case_insensitive(self):
        text = "[p]\nTOKEN = upper\nAccess_Token = mixed\n"
        scrubbed = _scrub_databrickscfg(text)
        assert "upper" not in scrubbed
        assert "mixed" not in scrubbed


class TestScrubJson:
    def test_redacts_secret_keys(self):
        payload = {
            "access_token": "dapi-secret",
            "host": "https://example.databricks.com",
        }
        scrubbed = _scrub_json(payload)
        assert isinstance(scrubbed, dict)
        assert scrubbed["access_token"] == "<redacted>"
        assert scrubbed["host"] == "https://example.databricks.com"

    def test_recurses_into_nested_structures(self):
        payload = {
            "profiles": [
                {"name": "DEFAULT", "client_secret": "abc"},
                {"name": "other", "password": "pw"},
            ]
        }
        scrubbed = _scrub_json(payload)
        assert scrubbed == {
            "profiles": [
                {"name": "DEFAULT", "client_secret": "<redacted>"},
                {"name": "other", "password": "<redacted>"},
            ]
        }

    def test_passes_through_scalars_and_non_secret_keys(self):
        assert _scrub_json("plain") == "plain"
        assert _scrub_json(42) == 42
        assert _scrub_json({"host": "x", "auth_type": "pat"}) == {
            "host": "x",
            "auth_type": "pat",
        }


class TestGetDatabricksProfiles:
    def _patched_run(self, monkeypatch, payload: dict, returncode: int = 0) -> None:
        def fake_run(args, **kwargs):
            return subprocess.CompletedProcess(args, returncode, stdout=json.dumps(payload))

        monkeypatch.setattr(db_mod, "run", fake_run)


class TestProbeUnityGatewayCapabilities:
    def test_scope_failure_matches_oauth_token_but_not_pat(self):
        assert db_mod._looks_like_scope_failure(
            "HTTP 403 Forbidden: Provided OAuth token does not have required scopes: unity-catalog"
        )
        assert not db_mod._looks_like_scope_failure(
            "HTTP 403 Forbidden: Provided access token does not have required scopes"
        )
        assert not db_mod._looks_like_scope_failure("HTTP 403: Missing Unity Catalog grants")

    def test_definitive_auth_failure_matches_invalid_token_403(self):
        # A stale PAT 403s with an "Invalid access token" body — that's the token being
        # rejected, not a missing grant, so it must classify as a definitive auth failure.
        assert db_mod.looks_like_definitive_auth_failure(
            'HTTP 403 Forbidden: {"error_code":403,"message":"Invalid access token."}'
        )
        assert db_mod.looks_like_definitive_auth_failure("HTTP 401: Unauthorized")
        assert db_mod.looks_like_definitive_auth_failure("HTTP 400: Invalid Token")
        # A plain permission 403 (missing grant) is left to permission routing.
        assert not db_mod.looks_like_definitive_auth_failure(
            "HTTP 403: Missing Unity Catalog grants"
        )

    def test_raise_for_invalid_access_token(self):
        with pytest.raises(db_mod.AuthTokenError) as e:
            db_mod.raise_for_invalid_access_token(WS, "HTTP 403 Forbidden: Invalid access token.")
        assert str(e.value) == "Your access token is expired or invalid."
        # No-op for a permission 403 or a clean result, so best-effort discovery still skips quietly.
        db_mod.raise_for_invalid_access_token(WS, "HTTP 403: Missing Unity Catalog grants")
        db_mod.raise_for_invalid_access_token(WS, None)

    def test_transient_classification_matches_retryable_statuses(self):
        for code in db_mod._HTTP_GET_RETRYABLE_STATUS_CODES:
            assert db_mod._looks_like_transient_failure(f"HTTP {code} Whatever")
        assert db_mod._looks_like_transient_failure("network error: connection reset")
        for code in (400, 404, 500, 501):
            assert not db_mod._looks_like_transient_failure(f"HTTP {code} Whatever")


class TestHttpGetJsonReason:
    """The `reason` string returned by `_http_get_json` must include the response body
    so callers (e.g. the Unity Gateway capability probe) can route on it. Before issue #84's fix
    the body was logged only when UCODE_DEBUG=1 and dropped from the bubbled error."""

    @staticmethod
    def _http_error(code: int, msg: str, body: str = ""):
        import io
        from unittest.mock import MagicMock
        from urllib.error import HTTPError

        fp = io.BytesIO(body.encode("utf-8")) if body else None
        return HTTPError(url="", code=code, msg=msg, hdrs=MagicMock(), fp=fp)

    def test_reason_includes_body_on_http_error(self):
        from unittest.mock import patch

        from ucode.databricks import _http_get_json

        exc = self._http_error(400, "Bad Request", body="Invalid Token")
        with patch("ucode.databricks._http_open", side_effect=exc):
            payload, reason = _http_get_json("https://x/y", "tok")
        assert payload is None
        assert "HTTP 400" in reason
        assert "Invalid Token" in reason

    def test_reason_without_body_is_status_only(self):
        from unittest.mock import patch

        from ucode.databricks import _http_get_json

        exc = self._http_error(404, "Not Found")
        with patch("ucode.databricks._http_open", side_effect=exc):
            payload, reason = _http_get_json("https://x/y", "tok")
        assert payload is None
        assert reason == "HTTP 404 Not Found"


class TestParseDatabricksCliVersion:
    def test_parses_standard_format(self):
        assert _parse_databricks_cli_version("Databricks CLI v0.299.2") == (0, 299, 2)

    def test_parses_without_v_prefix(self):
        assert _parse_databricks_cli_version("Databricks CLI 0.298.0") == (0, 298, 0)

    def test_returns_none_on_garbage(self):
        assert _parse_databricks_cli_version("not a version") is None


class TestDatabricksCliResolution:
    """Unit coverage for the multi-CLI resolver: `_iter_databricks_executables`,
    `_discover_databricks_clis`, `_select_databricks_cli`, and
    `databricks_cli_path`/`clear_databricks_cli_cache`. All patch discovery or
    the version-read subprocess directly — no real Databricks CLI is needed."""

    @pytest.fixture(autouse=True)
    def _fresh_databricks_cli_cache(self, monkeypatch):
        monkeypatch.setattr(db_mod.sys, "platform", "win32" if os.name == "nt" else "linux")
        clear_databricks_cli_cache()
        yield
        clear_databricks_cli_cache()

    # -- _iter_databricks_executables ---------------------------------------

    # -- _discover_databricks_clis -------------------------------------------

    # -- _select_databricks_cli -----------------------------------------------

    # -- databricks_cli_path ---------------------------------------------------

    # -- _read_databricks_cli_version -----------------------------------------

    # -- databricks_cli_installed ----------------------------------------------


class TestEnsureDatabricksCliVersion:
    @pytest.fixture(autouse=True)
    def _fresh_databricks_cli_cache(self):
        # Each test below gives its fake `databricks` script sole ownership of
        # PATH; a resolution cached from an earlier test must not leak in.
        clear_databricks_cli_cache()
        yield
        clear_databricks_cli_cache()

    def _fake_databricks(self, tmp_path, version_output: str) -> dict:
        _write_fake_executable(tmp_path, "databricks", f"print({version_output!r})\n")
        # Only the fake script is on PATH — with the developer's real PATH also
        # present, discovery would find the real `databricks` too and might
        # prefer it over the fake, depending on which is newer.
        env = {**os.environ, "PATH": str(tmp_path)}
        env.setdefault("PATHEXT", ".COM;.EXE;.BAT;.CMD")
        return env


class TestInstallDatabricksCli:
    @pytest.fixture(autouse=True)
    def _restore_path(self, monkeypatch):
        # Windows bootstrap refreshes PATH directly, outside monkeypatch's tracking.
        monkeypatch.setenv("PATH", os.environ.get("PATH", ""))


class TestClassifyModelFamily:
    """Recovers the bucket a model would land in from discovery, so a managed config's flat list
    can be translated into the per-family state each agent reads."""

    @pytest.mark.parametrize(
        ("model_id", "expected"),
        [
            ("system.ai.claude-opus-4-8", "opus"),
            ("system.ai.claude-sonnet-5", "sonnet"),
            ("databricks-claude-haiku-4-5", "haiku"),
            ("system.ai.claude-fable-5", "fable"),
            ("system.ai.gpt-5-3-codex", "codex"),
            ("system.ai.gemini-3-flash", "gemini"),
            ("system.ai.kimi-k2-7-code", "oss"),
            ("system.ai.glm-4-6", "oss"),
            ("system.ai.deepseek-v4-pro", "oss"),
            ("something-unrecognized", None),
        ],
    )
    def test_buckets_by_family(self, model_id, expected):
        assert classify_model_family(model_id) == expected


class TestCodingAgentConfigUrls:
    def test_collection_url(self):
        assert db_mod._coding_agent_config_url(WS) == f"{WS}/api/ai-gateway/v2/coding-agent-configs"

    def test_resource_url_appends_the_server_assigned_name(self):
        # The API templates Get/Update/Delete on `{name=coding-agent-configs/*}`, so the resource
        # name already carries the collection segment and must not be duplicated.
        url = db_mod._coding_agent_config_url(WS, "coding-agent-configs/abc123")
        assert url == f"{WS}/api/ai-gateway/v2/coding-agent-configs/abc123"

    def test_stray_slashes_are_tolerated(self):
        url = db_mod._coding_agent_config_url(WS, "/coding-agent-configs/abc123/")
        assert url == f"{WS}/api/ai-gateway/v2/coding-agent-configs/abc123"


class TestCodingAgentConfigCrudClients:
    CONFIG = {"default_agent": "CODING_AGENT_CLAUDE_CODE"}

    def test_update_mask_never_names_a_field_the_server_rejects(self):
        # The server's mutable set is the upper bound; `budget_id` is in it but deprecated and
        # rejected on write, so ucode must not name it. `default_options`/`tiers` are the legacy
        # model-only shape ucode never authors.
        assert "budget_id" not in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS
        assert "default_options" not in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS
        assert "tiers" not in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS
        assert "spec_version" not in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS
        assert "spend_tiers" not in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS
        assert "smart_defaults" in db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS

    def test_update_mask_covers_every_field_the_manifest_can_set(self):
        # A path ucode omits is a field a re-run silently cannot clear, since the server merges per
        # path. Derive the expectation from the serializer rather than restating it, so adding a
        # manifest field fails here instead of shipping a mask that can't clear it.
        from ucode.managed_setup import serialize_managed_config

        emitted = set(
            serialize_managed_config(
                {
                    "default_agent": "claude",
                    "enabled_agents": {
                        "claude": {"model_config": {"default_model": "system.ai.claude-opus-5"}}
                    },
                    "mcp_servers": {"names": ["main.default.databricks_sql"]},
                    "skills": {"names": ["main.default.triage"]},
                    "smart_defaults": {
                        "budget_id": "11111111-1111-1111-1111-111111111111",
                        "tiers": [],
                    },
                }
            )
        )
        assert set(db_mod.MANAGED_CONFIG_UPDATE_MASK_PATHS) == emitted


def test_importing_the_cli_does_not_load_the_databricks_sdk():
    # The SDK costs ~1 s to import, and every `ug` command (including each auth-token refresh)
    # imports the CLI.
    result = subprocess.run(
        [sys.executable, "-c", "import sys, ucode.cli; print('databricks.sdk' in sys.modules)"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


class TestSharedHostProfiles:
    SHARED = "https://acme.cloud.databricks.com"
    ENTRIES = [
        {"name": "other", "host": "https://acme.cloud.databricks.com", "workspace_id": "222"},
        {"name": "mine", "host": "https://acme.cloud.databricks.com/", "workspace_id": "111"},
        {"name": "pat", "host": "https://acme.cloud.databricks.com", "auth_type": "pat"},
    ]

    def _capture_login(self, monkeypatch, entries):
        calls = []
        monkeypatch.setattr(db_mod, "list_profile_entries", lambda **kw: entries)
        monkeypatch.setattr(db_mod, "databricks_cli_path", lambda: "databricks")
        monkeypatch.setattr(db_mod, "run", lambda cmd, **kwargs: calls.append(cmd))
        return calls


class TestModelServiceDestinationModels:
    def test_malformed_primary_keeps_known_relay_providers_but_not_catalog_identity(self):
        service = {
            "config": {
                "routing": {
                    "destinations": [
                        None,
                        {
                            "traffic_percentage": 100,
                            "external_model_config": {
                                "model_provider_service": "model-provider-services/main.team.provider",
                                "target": {"model": "gpt-6-luna"},
                            },
                        },
                    ]
                }
            }
        }

        assert db_mod.model_service_primary_providers(service) == ["main.team.provider"]
        assert db_mod.model_service_destination_models(service) is None

    def test_single_primary_without_traffic_is_live_for_both_consumers(self):
        service = {
            "config": {
                "routing": {
                    "destinations": [
                        {
                            "external_model_config": {
                                "model_provider_service": "model-provider-services/main.team.provider",
                                "target": {"model": "gpt-6-luna"},
                            }
                        }
                    ]
                }
            }
        }

        assert db_mod.model_service_primary_providers(service) == ["main.team.provider"]
        assert db_mod.model_service_destination_models(service) == ["gpt-6-luna"]

    @pytest.mark.parametrize(
        "destination,expected",
        [
            ({"external_model_config": {"target": {"model": "gpt-6-luna"}}}, "gpt-6-luna"),
            (
                {"pay_per_token_config": {"model": "models/system.ai.gpt-6-luna"}},
                "system.ai.gpt-6-luna",
            ),
        ],
    )
    def test_reads_model_identity_from_each_destination_type(self, destination, expected):
        service = {"config": {"routing": {"destinations": [destination]}}}
        assert db_mod.model_service_destination_models(service) == [expected]

    def test_includes_error_and_budget_fallbacks_but_ignores_idle_and_deleted(self):
        def external(model, **kwargs):
            return {"external_model_config": {"target": {"model": model}}, **kwargs}

        service = {
            "config": {
                "routing": {
                    "destinations": [
                        external("gpt-6-luna", traffic_percentage=100),
                        external("gpt-4o", traffic_percentage=0),
                        external("gpt-4o", traffic_percentage=100, is_deleted=True),
                    ],
                    "fallback": {
                        "destinations": [
                            external("gpt-6-astra"),
                            external("gpt-4o", is_deleted=True),
                        ]
                    },
                    "budget_fallbacks": [{"destination": external("gpt-6-sol")}],
                }
            }
        }

        assert db_mod.model_service_destination_models(service) == [
            "gpt-6-luna",
            "gpt-6-astra",
            "gpt-6-sol",
        ]

    @pytest.mark.parametrize(
        "service",
        [
            {},
            {"config": None},
            {"config": {"routing": {"destinations": []}}},
            {"config": {"routing": {"destinations": [{"external_model_config": {"target": {}}}]}}},
            {"config": {"routing": {"destinations": [{"pay_per_token_config": {"model": 123}}]}}},
            {"config": {"routing": {"destinations": [{"traffic_percentage": "100"}]}}},
            {
                "config": {
                    "routing": {
                        "destinations": [
                            {
                                "provisioned_throughput_config": {
                                    "model_serving_endpoint": "serving-endpoints/custom"
                                }
                            }
                        ]
                    }
                }
            },
        ],
    )
    def test_incomplete_identity_is_not_inferred(self, service):
        assert db_mod.model_service_destination_models(service) is None


class TestModelServicesNeedSubscriptionRelay:
    """A static model-service list launches relayed when a service routes to a relayed MPS."""

    @pytest.fixture(autouse=True)
    def _fresh_cache(self):
        db_mod.clear_model_services_cache()
        yield
        db_mod.clear_model_services_cache()

    @staticmethod
    def _service(name: str, *destinations: dict) -> dict:
        return {
            "name": f"model-services/{name}",
            "config": {"routing": {"destinations": list(destinations)}},
        }

    @staticmethod
    def _external(mps: str, traffic: int = 100) -> dict:
        return {
            "destination_type": "DESTINATION_TYPE_EXTERNAL_FOUNDATION_MODEL",
            "traffic_percentage": traffic,
            "external_model_config": {"model_provider_service": f"model-provider-services/{mps}"},
        }

    @staticmethod
    def _hosted(model: str) -> dict:
        return {
            "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
            "traffic_percentage": 100,
            "pay_per_token_config": {"model": f"models/{model}"},
        }

    @staticmethod
    def _mps(name: str, *, relayed: bool, provider_type: str = "anthropic") -> dict:
        return {"name": name, "provider_type": provider_type, "relayed": relayed}

    def _patch(
        self,
        monkeypatch,
        services: dict,
        relayed: set[str],
        *,
        openai: frozenset[str] = frozenset(),
    ) -> list[tuple[str, float]]:
        calls: list[tuple[str, float]] = []

        def get_service(name, _ws, _token, *, timeout):
            calls.append((name, timeout))
            return (services.get(name), None if name in services else "404")

        monkeypatch.setattr(db_mod, "get_model_service", get_service)
        monkeypatch.setattr(
            db_mod,
            "get_model_provider_service",
            lambda name, _ws, _token, *, timeout: (
                self._mps(
                    name,
                    relayed=name in relayed,
                    provider_type="openai" if name in openai else "anthropic",
                ),
                None,
            ),
        )
        return calls

    def test_relay_candidates_are_custom_three_part_names(self):
        models = [
            "system.ai.kimi",
            "main.default.sonnet[1m]",
            "main.default.mps.claude-sonnet-5-5",
            "claude-sonnet-5-5",
            "main.default.oss",
        ]
        assert db_mod.custom_model_services(models) == [
            "main.default.sonnet[1m]",
            "main.default.oss",
        ]
        assert db_mod.subscription_relay_candidates(models) == [
            "main.default.sonnet[1m]",
            "main.default.mps.claude-sonnet-5-5",
            "main.default.oss",
        ]


def test_model_service_backing_model_reads_the_first_live_foundation_model():
    from ucode.databricks import model_service_backing_model

    service = {
        "config": {
            "routing": {
                "destinations": [
                    {
                        "is_deleted": True,
                        "traffic_percentage": 100,
                        "pay_per_token_config": {"model": "models/system.ai.old"},
                    },
                    {
                        "traffic_percentage": 0,
                        "pay_per_token_config": {"model": "models/system.ai.idle"},
                    },
                    {
                        "traffic_percentage": 100,
                        "external_model_config": {"model_provider_service": "main.x.mps"},
                    },
                    {
                        "traffic_percentage": 100,
                        "pay_per_token_config": {
                            "model": "models/system.ai.databricks-claude-sonnet-4-6"
                        },
                    },
                ]
            }
        }
    }

    assert model_service_backing_model(service) == "system.ai.databricks-claude-sonnet-4-6"
    assert model_service_backing_model({"config": {}}) is None


class TestWindowsUgExe:
    def test_prefers_an_exe_then_the_exe_launcher_and_refuses_shims(self):
        assert db_mod.windows_ug_exe(r"C:\uv\bin\ug.exe", None) == r"C:\uv\bin\ug.exe"
        assert db_mod.windows_ug_exe(r"C:\tools\ug.cmd", r"C:\uv\bin\UG.EXE") == r"C:\uv\bin\UG.EXE"
        assert db_mod.windows_ug_exe("ug", r"C:\tools\ug.cmd") is None
        assert db_mod.windows_ug_exe("ug", None) is None
