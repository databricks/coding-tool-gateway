"""Tests for agents/claude.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ucode import databricks as db_mod
from ucode import managed_files
from ucode.agents import LaunchOptions, claude
from ucode.state import (
    MANAGED_OVERLAY_KEY,
)

WS = "https://example.databricks.com"
# A connection MCP proxy argv, used by the Claude MCP-registration helper tests.
# The leading element is the resolved `ug` binary path, so tests assert the tail.
GH_URL = f"{WS}/api/2.0/mcp/external/github"


def _proxy_argv() -> list[str]:
    from ucode.databricks import build_mcp_proxy_argv

    return build_mcp_proxy_argv(GH_URL, WS, "p")


def _managed_config_result(manifest: dict | None) -> SimpleNamespace:
    """A stand-in for `ManagedConfigResult` exposing only the `.manifest` attribute
    `write_tool_config` reads."""
    return SimpleNamespace(manifest=manifest)


@pytest.fixture(autouse=True)
def _avoid_real_managed_settings(monkeypatch):
    monkeypatch.setattr(claude, "_managed_settings_path", lambda: None)


@pytest.fixture(autouse=True)
def _default_managed_config_present(monkeypatch):
    """`write_tool_config` now decides overwrite-vs-preserve itself by calling
    `refresh_managed_config`. Default every test to "managed present" (current-HEAD wholesale
    overwrite), matching pre-existing tests that don't care about this axis, so they need no
    per-test mock; tests exercising the unmanaged path override this explicitly."""
    monkeypatch.setattr(
        claude, "refresh_managed_config", lambda *a, **kw: _managed_config_result({"claude": {}})
    )


class TestClaudeSpec:
    def test_binary(self):
        assert claude.SPEC["binary"] == "claude"

    def test_package(self):
        assert claude.SPEC["package"] == "@anthropic-ai/claude-code"

    def test_display(self):
        assert claude.SPEC["display"] == "Claude Code"


class TestRenderOverlay:
    def test_long_context_suffix_supports_major_only_claude_versions(self):
        assert claude._maybe_add_1m_suffix("system.ai.claude-sonnet-5") == (
            "system.ai.claude-sonnet-5[1m]"
        )

    def test_long_context_suffix_supports_gpt(self):
        assert claude._maybe_add_1m_suffix("system.ai.gpt-5-5") == ("system.ai.gpt-5-5[1m]")

    def test_does_not_set_anthropic_model_env(self):
        # We deliberately don't pin ANTHROPIC_MODEL: when set, Claude Code's
        # /model picker surfaces a duplicate catalog row on top of the family
        # alias from ANTHROPIC_DEFAULT_OPUS_MODEL. Default falls back to the
        # active family alias instead.
        overlay, _ = claude.render_overlay(
            WS, "databricks-claude-opus-4-7", claude_models={"opus": "databricks-claude-opus-4-7"}
        )
        assert "ANTHROPIC_MODEL" not in overlay["env"]

    def test_adds_1m_suffix_for_opus_4_6_and_later(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"opus": "databricks-claude-opus-4-7"}
        )
        assert overlay["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "databricks-claude-opus-4-7[1m]"

    def test_adds_1m_suffix_for_sonnet_4_6_and_later(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"sonnet": "databricks-claude-sonnet-4-7"}
        )
        assert (
            overlay["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "databricks-claude-sonnet-4-7[1m]"
        )

    def test_does_not_add_1m_suffix_for_haiku(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"haiku": "databricks-claude-haiku-4-6"}
        )
        assert overlay["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "databricks-claude-haiku-4-6"

    def test_does_not_duplicate_1m_suffix(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"opus": "databricks-claude-opus-4-7[1m]"}
        )
        assert overlay["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "databricks-claude-opus-4-7[1m]"

    def test_adds_1m_suffix_for_model_services_name(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"opus": "system.ai.claude-opus-4-8"}
        )
        assert overlay["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "system.ai.claude-opus-4-8[1m]"

    def test_no_1m_suffix_for_model_services_haiku(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={"haiku": "system.ai.claude-haiku-4-6"}
        )
        assert overlay["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "system.ai.claude-haiku-4-6"

    def test_default_model_picker_catalog_adds_uc_long_context_suffixes(self):
        catalog = claude.default_model_picker_catalog(
            {
                "opus": "system.ai.claude-opus-4-8",
                "sonnet": "system.ai.claude-sonnet-4-6",
                "haiku": "system.ai.claude-haiku-4-5",
            }
        )

        assert catalog.model_ids == [
            "system.ai.claude-opus-4-8[1m]",
            "system.ai.claude-sonnet-4-6[1m]",
            "system.ai.claude-haiku-4-5",
        ]
        assert catalog.model_id_to_display_name == {
            "system.ai.claude-opus-4-8[1m]": "Claude Opus 4.8",
            "system.ai.claude-sonnet-4-6[1m]": "Claude Sonnet 4.6",
            "system.ai.claude-haiku-4-5": "Claude Haiku 4.5",
        }

    def test_mps_picker_renders_default_shortcuts_before_catalog_rows(self):
        provider = "main.default.anthropic-mps"
        sonnet = "anthropic.claude-sonnet-4-6"
        opus = "anthropic.claude-opus-4-8"
        fable = "anthropic.claude-fable-5-1"
        defaults = {"sonnet": sonnet, "haiku": sonnet, "fable": fable}
        catalog = claude.default_model_picker_catalog(
            defaults,
            provider=provider,
            discovered_catalog=db_mod.AnthropicModelCatalog(
                model_ids=[sonnet, opus],
                model_id_to_display_name={sonnet: "Gateway Sonnet", opus: "Gateway Opus"},
                model_id_to_description={sonnet: "Configured Sonnet", opus: "Discovered Opus"},
            ),
        )
        overlay, _ = claude.render_overlay(
            WS, None, provider=provider, provider_models=defaults, picker_catalog=catalog
        )

        assert overlay["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] == sonnet
        assert overlay["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == sonnet
        assert overlay["modelPicker"] == {
            "replaceBuiltInOptions": True,
            "options": [
                {"model": "sonnet", "label": "Default Sonnet", "description": sonnet},
                {"model": "haiku", "label": "Default Haiku", "description": sonnet},
                {"model": "fable", "label": "Default Fable", "description": fable},
                {"model": sonnet, "label": "Gateway Sonnet", "description": "Configured Sonnet"},
                {"model": opus, "label": "Gateway Opus", "description": "Discovered Opus"},
            ],
        }

    @pytest.mark.parametrize(
        "configured_model", ["system.ai.claude-sonnet-5", "system.ai.claude-sonnet-5[1m]"]
    )
    def test_default_model_picker_catalog_keeps_launch_model_exact(self, configured_model):
        catalog = claude.default_model_picker_catalog(
            {
                "opus": "system.ai.claude-opus-4-8",
                "sonnet": configured_model,
            },
            launch_model="system.ai.claude-sonnet-5",
        )

        assert catalog.model_ids == [
            "system.ai.claude-opus-4-8[1m]",
            "system.ai.claude-sonnet-5",
        ]

    def test_custom_model_does_not_persist_model_selection(self):
        # Explicit model selection is launch-scoped and must not be written to settings.
        overlay, _ = claude.render_overlay(
            WS,
            "s4",
            claude_models={"opus": "system.ai.claude-opus-4-8", "sonnet": "system.ai.sonnet"},
            custom_model="main.aarushi.claude-opus-5",
        )
        env = overlay["env"]
        assert "ANTHROPIC_MODEL" not in env
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "system.ai.claude-opus-4-8[1m]"
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "system.ai.sonnet"
        assert "ANTHROPIC_DEFAULT_HAIKU_MODEL" not in env
        # No [1m] suffix is appended to the custom id — it's passed through verbatim.
        assert "main.aarushi.claude-opus-5" not in env.values()

    def test_custom_model_does_not_persist_fable_selection(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models={}, custom_model="system.ai.claude-fable-5"
        )
        assert "ANTHROPIC_MODEL" not in overlay["env"]
        assert "ANTHROPIC_DEFAULT_FABLE_MODEL" not in overlay["env"]

    def test_sets_anthropic_base_url(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert overlay["env"]["ANTHROPIC_BASE_URL"] == f"{WS}/ai-gateway/anthropic"

    def test_sets_custom_headers(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert "x-databricks-use-coding-agent-mode" in overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]

    def test_does_not_disable_experimental_betas(self):
        # Would suppress the beta header 1h prompt caching needs.
        overlay, _ = claude.render_overlay(WS, "s4")
        assert "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS" not in overlay["env"]

    def test_enables_prompt_caching_1h(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert overlay["env"]["ENABLE_PROMPT_CACHING_1H"] == "1"

    def test_enables_tool_search(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert overlay["env"]["ENABLE_TOOL_SEARCH"] == "true"

    def test_enables_use_gateway(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert overlay["env"]["CLAUDE_CODE_USE_GATEWAY"] == "1"

    def test_relayed_omits_api_key_helper(self):
        # Claude Code's own subscription OAuth must own Authorization; an
        # apiKeyHelper would outrank it.
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="c.s.mps",
            relayed=True,
            relayed_base_url="http://127.0.0.1:9",
        )
        assert "apiKeyHelper" not in overlay

    def test_relayed_points_base_url_at_proxy(self):
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="c.s.mps",
            relayed=True,
            relayed_base_url="http://127.0.0.1:9",
        )
        assert overlay["env"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:9"

    def test_relayed_sends_mps_header_but_not_swap_token(self):
        # The MPS header selects the service; the swap token is injected by the
        # proxy, never written into settings.
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="c.s.mps",
            relayed=True,
            relayed_base_url="http://127.0.0.1:9",
        )
        headers = overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]
        assert "Databricks-Model-Provider-Service: c.s.mps" in headers
        assert "X-Databricks-AI-Gateway-Token" not in headers

    def test_model_overrides_when_all_provided(self):
        models = {
            "sonnet": "databricks-claude-sonnet-4-6",
            "opus": "databricks-claude-opus-4-7",
            "haiku": "databricks-claude-haiku-4-6",
        }
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        env = overlay["env"]
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "databricks-claude-sonnet-4-6[1m]"
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "databricks-claude-opus-4-7[1m]"
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "databricks-claude-haiku-4-6"

    def test_model_overrides_partial(self):
        models = {"sonnet": "s4"}
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        env = overlay["env"]
        assert "ANTHROPIC_DEFAULT_SONNET_MODEL" in env
        assert "ANTHROPIC_DEFAULT_OPUS_MODEL" not in env

    def test_model_overrides_not_set_when_no_models(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        env = overlay["env"]
        assert "ANTHROPIC_DEFAULT_SONNET_MODEL" not in env

    def test_fable_pinned_by_default_when_discovered(self):
        models = {"fable": "databricks-claude-fable-5", "opus": "databricks-claude-opus-4-8"}
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        env = overlay["env"]
        assert env["ANTHROPIC_DEFAULT_FABLE_MODEL"] == "databricks-claude-fable-5"
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "databricks-claude-opus-4-8[1m]"

    def test_discovered_fable_uses_unsuffixed_model_id(self):
        models = {"fable": "system.ai.claude-fable-5"}
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        env = overlay["env"]
        # Fable 5 is 1M-context by default, so no `[1m]` suffix is appended.
        assert env["ANTHROPIC_DEFAULT_FABLE_MODEL"] == "system.ai.claude-fable-5"

    def test_fable_not_pinned_when_not_discovered(self):
        models = {"opus": "databricks-claude-opus-4-8"}
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        assert "ANTHROPIC_DEFAULT_FABLE_MODEL" not in overlay["env"]

    def test_fable_not_pinned_under_provider(self):
        # A Model Provider Service routes by header and pins no Databricks model.
        models = {"fable": "databricks-claude-fable-5"}
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models=models, provider="main.x.claude-svc"
        )
        assert "ANTHROPIC_DEFAULT_FABLE_MODEL" not in overlay["env"]

    def test_provider_adds_routing_header(self):
        overlay, _ = claude.render_overlay(WS, "s4", provider="main.aarushi.aarushi-claude")
        headers = overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]
        assert "Databricks-Model-Provider-Service: main.aarushi.aarushi-claude" in headers
        assert "Databricks-Model-Service-Parent-Schema" not in headers

    def test_provider_skips_model_pinning(self):
        models = {
            "opus": "databricks-claude-opus-4-7",
            "sonnet": "databricks-claude-sonnet-4-6",
            "haiku": "databricks-claude-haiku-4-6",
        }
        overlay, _ = claude.render_overlay(
            WS, "s4", claude_models=models, provider="main.aarushi.aarushi-claude"
        )
        env = overlay["env"]
        assert "ANTHROPIC_DEFAULT_OPUS_MODEL" not in env
        assert "ANTHROPIC_DEFAULT_SONNET_MODEL" not in env
        assert "ANTHROPIC_DEFAULT_HAIKU_MODEL" not in env

    def test_no_provider_header_without_flag(self):
        overlay, _ = claude.render_overlay(WS, "s4")
        assert "Databricks-Model-Provider-Service" not in overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]

    def test_parent_adds_discovery_header(self):
        overlay, _ = claude.render_overlay(
            WS,
            "s4",
            claude_models={"sonnet": "system.ai.claude-sonnet-4-6"},
            parent_schema="main.default",
            static_models=["system.ai.claude-sonnet-4-6"],
        )
        headers = overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]
        assert "Databricks-Model-Service-Parent-Schema: main.default" in headers
        assert "Databricks-Model-Provider-Service" not in headers
        assert "ANTHROPIC_DEFAULT_SONNET_MODEL" not in overlay["env"]
        assert "availableModels" not in overlay

    def test_managed_http_headers_added(self):
        overlay, _ = claude.render_overlay(
            WS, "s4", managed_http_headers={"x-databricks-workspace": "eng-ml-inference"}
        )
        lines = overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"].splitlines()
        assert "x-databricks-workspace: eng-ml-inference" in lines
        # ucode's own headers are still emitted alongside the admin header.
        assert "x-databricks-use-coding-agent-mode: true" in lines

    def test_bedrock_provider_pins_model_ids(self):
        provider_models = {
            "opus": "global.anthropic.claude-opus-4-8",
            "sonnet": "us.anthropic.claude-sonnet-4-6",
            "haiku": "anthropic.claude-haiku-4-5",
        }
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="main.bob.bedrock-svc",
            provider_models=provider_models,
        )
        env = overlay["env"]
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "global.anthropic.claude-opus-4-8"
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "us.anthropic.claude-sonnet-4-6"
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "anthropic.claude-haiku-4-5"
        # Bedrock ids are pinned verbatim — no `[1m]` suffix mangling.
        assert "[1m]" not in env["ANTHROPIC_DEFAULT_OPUS_MODEL"]
        assert (
            "Databricks-Model-Provider-Service: main.bob.bedrock-svc"
            in env["ANTHROPIC_CUSTOM_HEADERS"]
        )

    @pytest.mark.parametrize("explicit_model", [None, "backup-coding"])
    def test_custom_provider_default_preserves_explicit_model(self, explicit_model):
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="main.default.custom",
            provider_models={"default": "team-coding"},
            route_root_model=explicit_model,
        )

        assert overlay["env"]["ANTHROPIC_MODEL"] == (explicit_model or "team-coding")
        assert not any(key.startswith("ANTHROPIC_DEFAULT_") for key in overlay["env"])

    def test_non_relayed_provider_pins_tier_via_anthropic_model(self):
        # A non-relayed api-key Anthropic MPS launched on a specific tier: the tier
        # rides ANTHROPIC_MODEL (route_root_model), the routing header selects the
        # service, and the gateway apiKeyHelper is still written (unlike relayed).
        overlay, _ = claude.render_overlay(
            WS,
            None,
            provider="main.mcao.anthropic-mps",
            route_root_model="claude-haiku-4-5",
        )
        env = overlay["env"]
        assert env["ANTHROPIC_MODEL"] == "claude-haiku-4-5"
        assert (
            "Databricks-Model-Provider-Service: main.mcao.anthropic-mps"
            in (env["ANTHROPIC_CUSTOM_HEADERS"])
        )
        assert "apiKeyHelper" in overlay

    def test_picker_labels_show_raw_routable_id(self):
        # We deliberately don't set the `_NAME` companion env vars. Showing the
        # raw `system.ai.…` / `databricks-…` id in the picker label tells users
        # exactly which gateway-routable model is behind each shortcut, which is
        # more useful than a friendly catalog label for Databricks routing.
        models = {
            "opus": "system.ai.claude-opus-4-8",
            "sonnet": "databricks-claude-sonnet-4-6",
            "haiku": "system.ai.claude-haiku-4-5",
        }
        overlay, _ = claude.render_overlay(WS, "s4", claude_models=models)
        env = overlay["env"]
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "system.ai.claude-opus-4-8[1m]"
        assert "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME" not in env
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "databricks-claude-sonnet-4-6[1m]"
        assert "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME" not in env
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "system.ai.claude-haiku-4-5"
        assert "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME" not in env

    def test_managed_keys_include_api_key_helper(self):
        _, keys = claude.render_overlay(WS, "s4")
        assert ["apiKeyHelper"] in keys

    def test_managed_keys_include_env_entries(self):
        _, keys = claude.render_overlay(WS, "s4")
        env_keys = [k for k in keys if len(k) == 2 and k[0] == "env"]
        assert len(env_keys) > 0

    def test_static_models_populates_picker(self):
        # Static models are written into the picker allow-list.
        static = ["system.ai.claude-opus-4-8", "system.ai.gpt-5-6-sol"]
        overlay, keys = claude.render_overlay(WS, "s4", static_models=static)
        assert overlay["availableModels"] == static
        assert overlay["enforceAvailableModels"] is True
        assert overlay["modelPicker"]["replaceBuiltInOptions"] is True
        assert len(overlay["modelPicker"]["options"]) == 2
        assert overlay["modelPicker"]["options"][0]["model"] == "system.ai.claude-opus-4-8"
        assert overlay["modelPicker"]["options"][0]["label"] == "Claude Opus 4.8"
        assert overlay["modelPicker"]["options"][1] == {
            "model": "system.ai.gpt-5-6-sol[1m]",
            "label": "GPT 5.6 Sol",
        }

    def test_static_models_keys_tracked(self):
        # The picker keys are added to managed_keys so they're tracked in the managed file.
        static = ["system.ai.claude-opus-4-8"]
        _, keys = claude.render_overlay(WS, "s4", static_models=static)
        assert ["availableModels"] in keys
        assert ["enforceAvailableModels"] in keys
        assert ["modelPicker"] in keys

    def test_static_models_skipped_when_provider_set(self):
        # When routing through an MPS provider, static models are ignored.
        static = ["system.ai.claude-opus-4-8"]
        overlay, _ = claude.render_overlay(WS, "s4", provider="main.x.mps", static_models=static)
        assert "availableModels" not in overlay
        assert "modelPicker" not in overlay

    def test_static_models_skipped_when_relayed_through_a_provider(self):
        # A relayed Model Provider Service supplies the catalog; static models are ignored.
        static = ["system.ai.claude-opus-4-8"]
        overlay, _ = claude.render_overlay(
            WS,
            "s4",
            provider="main.default.anthropic",
            relayed=True,
            relayed_base_url="http://localhost:8000",
            static_models=static,
        )
        assert "availableModels" not in overlay
        assert "modelPicker" not in overlay

    @pytest.mark.parametrize("source", ["static", "discovered"])
    def test_picker_description_hides_gateway_prefix_without_changing_model(self, source):
        glm = "anthropic-aigw-77df06ae-system.ai.glm-5-3-flash"
        gpt = "anthropic-aigw-c442a48e-system.ai.gpt-6-1-sol"
        short_gpt = "anthropic-aigw-c442a48-system.ai.gpt-6-1-sol[1m]"
        plain = "system.ai.claude-haiku-5-5"
        models = [glm, gpt, short_gpt, plain]
        kwargs = (
            {"static_models": models}
            if source == "static"
            else {
                "picker_catalog": db_mod.AnthropicModelCatalog(
                    model_ids=models, model_id_to_display_name={}
                )
            }
        )

        overlay, _ = claude.render_overlay(WS, "s4", **kwargs)

        options = overlay["modelPicker"]["options"]
        assert [option["model"] for option in options] == [glm, f"{gpt}[1m]", short_gpt, plain]
        assert options[0]["description"] == "Managed by your organization (system.ai.glm-5-3-flash)"
        assert (
            options[1]["description"] == "Managed by your organization (system.ai.gpt-6-1-sol[1m])"
        )
        assert options[2]["description"] == options[1]["description"]
        assert "description" not in options[3]
        if source == "static":
            assert overlay["availableModels"] == models
            assert all("behavesAs" not in option for option in options)

    def test_picker_preserves_explicit_description_for_gateway_alias(self):
        model = "anthropic-aigw-1234abcd-system.ai.claude-haiku-5-5"
        catalog = db_mod.AnthropicModelCatalog(
            model_ids=[model],
            model_id_to_display_name={model: "Claude Haiku 5.5"},
            model_id_to_description={model: "For quick tasks"},
        )

        overlay, _ = claude.render_overlay(WS, "s4", picker_catalog=catalog)

        assert overlay["modelPicker"]["options"] == [
            {
                "model": model,
                "label": "Claude Haiku 5.5",
                "description": "For quick tasks",
                "behavesAs": "claude-haiku-5-5",
            }
        ]

    def test_static_models_kept_when_relayed_without_a_provider(self):
        # A static list naming a relay-backed model service launches relayed, and the admin's
        # list still owns the picker and allow-list.
        static = ["main.default.claude-anthropic-sonnet-5-5", "main.default.oss-large"]
        overlay, _ = claude.render_overlay(
            WS, "s4", relayed=True, relayed_base_url="http://localhost:8000", static_models=static
        )
        assert overlay["availableModels"] == static
        assert overlay["modelPicker"]["replaceBuiltInOptions"] is True
        assert "apiKeyHelper" not in overlay
        assert "Databricks-Model-Provider-Service" not in overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]

    def test_static_models_label_is_prettified(self):
        static = [
            "system.ai.claude-opus-4-8",
            "system.ai.glm-5-3",
            "system.ai.kimi-k3",
            "databricks-custom-model",
            "main.default.lilly-personal-anthropic.claude-haiku-5-5",
            "main.default.lilly-personal-anthropic.claude-opus-5-5",
            "main.default.lilly-personal-anthropic.claude-sonnet-5-5",
        ]
        overlay, _ = claude.render_overlay(WS, "s4", static_models=static)
        labels = [opt["label"] for opt in overlay["modelPicker"]["options"]]
        assert labels == [
            "Claude Opus 4.8",
            "GLM 5.3",
            "Kimi K3",
            "Databricks Custom Model",
            "Claude Haiku 5.5",
            "Claude Opus 5.5",
            "Claude Sonnet 5.5",
        ]
        assert overlay["availableModels"] == static
        assert [opt["model"] for opt in overlay["modelPicker"]["options"]] == static


class TestRenderOverlayOtelTracing:
    def test_otel_tracing_off_by_default(self):
        overlay, _ = claude.render_overlay(WS, "s4", claude_models={"opus": "system.ai.x"})
        assert "otelHeadersHelper" not in overlay
        assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in overlay["env"]
        assert "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT" not in overlay["env"]

    def test_otel_tracing_writes_env_and_refreshing_headers_helper(self):
        overlay, _ = claude.render_overlay(WS, "s4", otel_tracing=True)
        env = overlay["env"]
        assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
        assert env["CLAUDE_CODE_ENHANCED_TELEMETRY_BETA"] == "1"
        assert env["OTEL_TRACES_EXPORTER"] == "otlp"
        assert env["OTEL_EXPORTER_OTLP_TRACES_PROTOCOL"] == "http/protobuf"
        assert env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] == f"{WS}/ai-gateway/otel/v1/traces"
        assert env["CLAUDE_CODE_OTEL_HEADERS_HELPER_DEBOUNCE_MS"] == "900000"
        assert env["CLAUDE_CODE_PROPAGATE_TRACEPARENT"] == "1"
        assert "otel-headers" in overlay["otelHeadersHelper"]
        assert "OTEL_EXPORTER_OTLP_TRACES_HEADERS" not in env

    def test_otel_tracing_keys_are_managed(self):
        _, keys = claude.render_overlay(WS, "s4", otel_tracing=True)
        assert ["otelHeadersHelper"] in keys
        assert ["env", "CLAUDE_CODE_ENABLE_TELEMETRY"] in keys
        assert ["env", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] in keys


class TestRenderOverlayUserAgent:
    def _ua(self, monkeypatch) -> str:
        monkeypatch.setattr(claude, "ug_version", lambda: "0.1.0")
        monkeypatch.setattr(claude, "agent_version", lambda binary: "2.1.136")
        overlay, _ = claude.render_overlay(WS, "s4")
        return overlay["env"]["ANTHROPIC_CUSTOM_HEADERS"]


class TestMergeAnthropicCustomHeaders:
    def test_removes_stale_parent_header(self):
        existing = "X-User: keep\nDatabricks-Model-Service-Parent-Schema: main.default"
        managed = "x-databricks-use-coding-agent-mode: true"

        merged = claude._merge_anthropic_custom_headers(existing, managed)

        assert "X-User: keep" in merged
        assert "Databricks-Model-Service-Parent-Schema" not in merged

    def test_merges_existing_settings_with_ucode_managed_headers(self):
        headers_from_existing_settings = "\n".join(
            [
                "X-User-Header: keep-me",
                "user-agent: custom-agent",
            ]
        )
        headers_managed_by_ucode = "\n".join(
            [
                "x-databricks-use-coding-agent-mode: true",
                "User-Agent: ucode/1.0 claude/2.0",
            ]
        )

        merged_headers = claude._merge_anthropic_custom_headers(
            headers_from_existing_settings, headers_managed_by_ucode
        )

        assert merged_headers.splitlines() == [
            "X-User-Header: keep-me",  # Preserved from existing settings.
            "User-Agent: ucode/1.0 claude/2.0",  # From ucode; overwrites existing.
            "x-databricks-use-coding-agent-mode: true",  # Newly added by ucode.
        ]

    def test_preserves_existing_header_order(self):
        headers_from_existing_settings = "\n".join(
            [
                "x-databricks-use-coding-agent-mode: true",
                "User-Agent: ucode/0.1.0+41.gd09c080 claude/2.1.258",
                "meep: lala",
            ]
        )
        headers_managed_by_ucode = "\n".join(
            [
                "x-databricks-use-coding-agent-mode: true",
                "User-Agent: ucode/1.0 claude/2.0",
            ]
        )

        merged_headers = claude._merge_anthropic_custom_headers(
            headers_from_existing_settings, headers_managed_by_ucode
        )

        assert merged_headers.splitlines() == [
            "x-databricks-use-coding-agent-mode: true",  # From ucode; overwrites existing.
            "User-Agent: ucode/1.0 claude/2.0",  # From ucode; overwrites existing.
            "meep: lala",  # Preserved from existing settings in its original position.
        ]

    def test_preserves_existing_request_tags_when_ucode_has_none(self):
        existing = "databricks-ai-gateway-request-tags: source=isaac-cli"
        managed = "x-databricks-use-coding-agent-mode: true"

        merged = claude._merge_anthropic_custom_headers(existing, managed)

        assert merged.splitlines() == [
            "databricks-ai-gateway-request-tags: source=isaac-cli",
            "x-databricks-use-coding-agent-mode: true",
        ]

    def test_replaces_existing_request_tags_when_ucode_sets_them(self):
        existing = "databricks-ai-gateway-request-tags: source=isaac-cli\nmeep: lala"
        managed = 'Databricks-Ai-Gateway-Request-Tags: {"team":"infra"}'

        merged = claude._merge_anthropic_custom_headers(existing, managed)

        assert merged.splitlines() == [
            'Databricks-Ai-Gateway-Request-Tags: {"team":"infra"}',
            "meep: lala",
        ]


class TestRenderOverlayWebSearchDisable:
    def test_settings_overlay_never_includes_mcp_servers(self):
        # MCP servers belong in ~/.claude.json, not settings.json.
        overlay, _ = claude.render_overlay(WS, "s4", disable_web_search=True)
        assert "mcpServers" not in overlay

    def test_disables_builtin_websearch_when_requested(self):
        # A bare `permissions.deny` entry removes the built-in WebSearch tool
        # from Claude's context (Claude Code has no `disabledTools` setting).
        overlay, _ = claude.render_overlay(WS, "s4", disable_web_search=True)
        assert overlay["permissions"] == {"deny": ["WebSearch"]}

    def test_no_disable_when_not_requested(self):
        overlay, _ = claude.render_overlay(WS, "s4", disable_web_search=False)
        assert "permissions" not in overlay

    def test_managed_keys_include_disabled_tools_when_set(self):
        _, keys = claude.render_overlay(WS, "s4", disable_web_search=True)
        assert ["permissions", "deny"] in keys

    def test_managed_keys_omit_disabled_tools_when_not_set(self):
        _, keys = claude.render_overlay(WS, "s4", disable_web_search=False)
        assert ["permissions", "deny"] not in keys


class TestWebSearchMcpEntry:
    def test_entry_uses_selected_profile(self):
        entry = claude._web_search_mcp_entry(WS, "search-model", "custom-profile")
        assert entry["env"] == {
            "DATABRICKS_HOST": WS,
            "UCODE_WEB_SEARCH_MODEL": "search-model",
            "DATABRICKS_CONFIG_PROFILE": "custom-profile",
        }


class TestResolveWebSearchModel:
    def test_uses_explicit_override(self):
        assert claude._resolve_web_search_model({"web_search_model": "explicit"}) == "explicit"

    def test_falls_back_to_first_codex_model(self):
        state = {"codex_models": ["m1", "m2"]}
        assert claude._resolve_web_search_model(state) == "m1"

    def test_returns_none_when_no_codex_models(self):
        assert claude._resolve_web_search_model({}) is None
        assert claude._resolve_web_search_model({"codex_models": []}) is None

    @pytest.mark.parametrize(
        ("models", "expected"),
        [
            (["", " ", "m1", "m2"], "m1"),
            ([None, 42, False, {"name": "not-a-model"}, " m1 ", "m2"], "m1"),
            ([None, 42, "", " "], None),
            ([None, "", "system.ai.gpt-5-mini", " system.ai.gpt-6-luna "], "system.ai.gpt-6-luna"),
        ],
    )
    def test_ignores_invalid_saved_model_entries(self, models, expected):
        assert claude._resolve_web_search_model({"codex_models": models}) == expected

    def test_override_wins_over_codex_models(self):
        state = {
            "web_search_model": "winner",
            "codex_models": ["system.ai.gpt-6-luna", "system.ai.gpt-5-mini"],
        }
        assert claude._resolve_web_search_model(state) == "winner"


class TestClaudeDefaultModel:
    def test_prefers_opus(self):
        state = {"claude_models": {"fable": "f5", "sonnet": "s4", "opus": "o4", "haiku": "h4"}}
        assert claude.default_model(state) == "o4"

    def test_falls_back_to_sonnet(self):
        state = {"claude_models": {"sonnet": "s4", "haiku": "h4"}}
        assert claude.default_model(state) == "s4"

    def test_falls_back_to_haiku(self):
        state = {"claude_models": {"fable": "f5", "haiku": "h4"}}
        assert claude.default_model(state) == "h4"

    def test_fable_only_workspace_has_a_default(self):
        assert claude.default_model({"claude_models": {"fable": "f5"}}) == "f5"

    def test_returns_none_when_no_models(self):
        assert claude.default_model({}) is None
        assert claude.default_model({"claude_models": {}}) is None


class TestClaudeValidateCmd:
    def test_starts_with_binary(self):
        cmd = claude.validate_cmd("claude")
        assert cmd[0] == "claude"

    def test_has_p_flag(self):
        cmd = claude.validate_cmd("claude")
        assert "-p" in cmd

    def test_uses_ucode_settings_file(self):
        cmd = claude.validate_cmd("claude")
        assert cmd[:3] == ["claude", "--settings", str(claude.CLAUDE_SETTINGS_PATH)]

    def test_has_max_turns(self):
        cmd = claude.validate_cmd("claude")
        assert "--max-turns" in cmd
        idx = cmd.index("--max-turns")
        assert cmd[idx + 1] == "1"


FAKE_MANAGED_PATH = Path("/tmp/ucode-test/managed-settings.json")


class TestWriteToolConfigManagedSettings:
    """Every normal configuration also writes Claude Code's OS-managed settings."""

    def _patch(self, monkeypatch, private_writes, managed_writes, existing_by_path=None):
        existing_by_path = existing_by_path or {}
        monkeypatch.setattr(claude, "backup_existing_file", lambda *a, **kw: True)
        # Deep-copy the seeded existing content so the compose step can't mutate the fixture.
        monkeypatch.setattr(
            claude,
            "read_json_safe",
            lambda path: json.loads(json.dumps(existing_by_path.get(str(path), {}))),
        )
        monkeypatch.setattr(
            claude,
            "write_json_file",
            lambda path, payload: private_writes.append((str(path), payload)),
        )
        monkeypatch.setattr(claude, "save_state", lambda state: None)
        monkeypatch.setattr(claude, "_register_web_search_mcp", lambda *a, **kw: True)
        monkeypatch.setattr(claude, "managed_writes_allowed", lambda: True)
        # By default ucode has no baseline/last-applied snapshot, so an admin's managed-file picker
        # is kept (nothing to revert against).
        monkeypatch.setattr(
            claude,
            "managed_file_snapshots",
            lambda tool, parser: managed_files.ManagedFileSnapshots(None, None),
        )
        # Deterministic managed path, and a mocked sudo writer so NO real sudo/`/etc` write happens.
        monkeypatch.setattr(claude, "_managed_settings_path", lambda: FAKE_MANAGED_PATH)

        def fake_read(path):
            if str(path) in existing_by_path:
                return json.dumps(existing_by_path[str(path)])
            return None

        monkeypatch.setattr(claude, "read_managed_file", fake_read)
        # The skip-opt-out check reads through managed_files directly, so patch both bindings.
        monkeypatch.setattr(managed_files, "read_managed_file", fake_read)
        monkeypatch.setattr(claude, "mark_managed_file_verified", lambda *a, **kw: None)

        def fake_write_managed(path, text, **kwargs):
            managed_writes.append((str(path), text))
            return "written"

        monkeypatch.setattr(claude, "reconcile_managed_file", fake_write_managed)

    def _write_managed_model_defaults(
        self,
        monkeypatch,
        *,
        coding_agent_config_defaults: dict[str, str],
        managed_settings_defaults: dict[str, str],
        ucode_defaults: dict[str, str],
    ) -> dict[str, str]:
        private_writes: list = []
        managed_writes: list = []
        managed_settings_env = {
            claude.CLAUDE_DEFAULT_MODEL_ENV_KEYS[family]: model
            for family, model in managed_settings_defaults.items()
        }
        self._patch(
            monkeypatch,
            private_writes,
            managed_writes,
            {str(FAKE_MANAGED_PATH): {"env": managed_settings_env}},
        )
        resolved_defaults = coding_agent_config_defaults or ucode_defaults
        state = {
            "workspace": WS,
            "codex_models": [],
            "claude_models": resolved_defaults,
        }
        if coding_agent_config_defaults:
            state[MANAGED_OVERLAY_KEY] = {"claude_models": ucode_defaults}

        claude.write_tool_config(
            state,
            next(iter(resolved_defaults.values()), "test-model"),
            coding_agent_config_defaults=coding_agent_config_defaults,
        )

        _, text = managed_writes[0]
        written_env = json.loads(text)["env"]
        return {
            family: written_env[key]
            for family, key in claude.CLAUDE_DEFAULT_MODEL_ENV_KEYS.items()
            if key in written_env
        }

    def _sudo_counting_env(self, tmp_path, monkeypatch):
        """Real reconcile flow with privileged writes counted instead of actually run."""
        managed_path = tmp_path / "managed-settings.json"
        backup_dir = tmp_path / "managed-backups"
        sudo_writes: list[str] = []
        monkeypatch.setattr(managed_files, "managed_files_supported", lambda: True)
        monkeypatch.setattr(managed_files, "current_os", lambda: managed_files.OS.LINUX)
        monkeypatch.setattr(managed_files, "MANAGED_BACKUP_DIR", backup_dir)
        monkeypatch.setattr(
            managed_files, "MANAGED_BACKUP_MANIFEST_PATH", backup_dir / "manifest.json"
        )

        def _write(target, text):
            sudo_writes.append(text)
            target.write_text(text, encoding="utf-8")

        monkeypatch.setattr(managed_files, "_sudo_replace", _write)
        monkeypatch.setattr(managed_files, "_sudo_remove", lambda *a: sudo_writes.append("remove"))
        monkeypatch.setattr(claude, "_managed_settings_path", lambda: managed_path)
        monkeypatch.setattr(claude, "managed_writes_allowed", lambda: True)
        monkeypatch.setattr(managed_files.sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(claude, "backup_existing_file", lambda *a, **kw: True)
        monkeypatch.setattr(claude, "save_state", lambda state: None)
        monkeypatch.setattr(claude, "ug_version", lambda: "1.0")
        monkeypatch.setattr(claude, "agent_version", lambda _binary: "2.0")
        monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "ucode-settings.json")
        monkeypatch.setattr(
            claude,
            "refresh_managed_config",
            lambda *a, **kw: _managed_config_result({"claude": {}}),
        )
        return managed_path, sudo_writes

    def test_static_auto_row_adds_one_row_and_keeps_replacement_picker(self):
        from ucode.agents.claude_auto import (
            AUTO_DESCRIPTION,
            add_picker_entry,
            auto_variant,
            is_auto_model,
        )

        sonnet = "system.ai.claude-sonnet-5-5"
        haiku = "system.ai.claude-haiku-4-5"
        settings = {
            "env": {"ANTHROPIC_MODEL": haiku},
            "availableModels": [sonnet, haiku],
            "enforceAvailableModels": True,
            "modelPicker": {
                "replaceBuiltInOptions": True,
                "options": [
                    {"model": sonnet, "label": "Sonnet 5.5"},
                    {"model": haiku, "label": "Haiku 4.5"},
                ],
            },
        }
        result = add_picker_entry(settings, static_auto_row=True)
        assert result["modelPicker"]["replaceBuiltInOptions"] is True
        options = result["modelPicker"]["options"]
        # Auto is the first UG row; the catalog's own rows keep their order after it.
        assert is_auto_model(options[0]["model"])
        assert [row["model"] for row in options[1:]] == [sonnet, haiku]
        auto_rows = [row for row in options if is_auto_model(row["model"])]
        # Exactly one Auto row, pointing at the variant of the configured default model.
        assert len(auto_rows) == 1
        assert auto_rows[0]["model"] == auto_variant({"model": haiku})
        assert auto_rows[0]["label"] == "Auto"
        assert auto_rows[0]["description"] == AUTO_DESCRIPTION
        sonnet_variant = auto_variant({"model": sonnet})
        haiku_variant = auto_variant({"model": haiku})
        assert result["modelOverrides"] == {sonnet_variant: sonnet, haiku_variant: haiku}
        assert result["availableModels"] == [sonnet, haiku, sonnet_variant, haiku_variant]
        assert result["enforceAvailableModels"] is True
        # The input settings are not mutated.
        assert "modelOverrides" not in settings

    def test_static_auto_row_reconfigure_moves_trailing_auto_first(self):
        from ucode.agents.claude_auto import (
            AUTO_DESCRIPTION,
            add_picker_entry,
            auto_variant,
            is_auto_model,
        )

        sonnet = "system.ai.claude-sonnet-5-5"
        haiku = "system.ai.claude-haiku-4-5"
        sonnet_variant = auto_variant({"model": sonnet})
        haiku_variant = auto_variant({"model": haiku})
        # A file installed by an earlier build, with the Auto row last.
        installed = {
            "env": {"ANTHROPIC_MODEL": sonnet},
            "availableModels": [sonnet, haiku, sonnet_variant, haiku_variant],
            "modelOverrides": {sonnet_variant: sonnet, haiku_variant: haiku},
            "modelPicker": {
                "replaceBuiltInOptions": True,
                "options": [
                    {"model": sonnet, "label": "Sonnet 5.5"},
                    {"model": haiku, "label": "Haiku 4.5"},
                    {"model": sonnet_variant, "label": "Auto", "description": AUTO_DESCRIPTION},
                ],
            },
        }
        result = add_picker_entry(installed, static_auto_row=True)
        assert result["modelPicker"]["options"] == [
            {"model": sonnet_variant, "label": "Auto", "description": AUTO_DESCRIPTION},
            {"model": sonnet, "label": "Sonnet 5.5"},
            {"model": haiku, "label": "Haiku 4.5"},
        ]
        assert result["modelOverrides"] == installed["modelOverrides"]
        assert result["availableModels"] == installed["availableModels"]
        # Reconfiguring again is a no-op.
        assert add_picker_entry(result, static_auto_row=True) == result
        assert sum(is_auto_model(row["model"]) for row in result["modelPicker"]["options"]) == 1

    def test_custom_slot_mode_still_replaces_built_in_options(self):
        from ucode.agents.claude_auto import add_picker_entry, auto_variant

        sonnet = "system.ai.claude-sonnet-5-5"
        settings = {
            "modelPicker": {
                "replaceBuiltInOptions": True,
                "options": [{"model": sonnet, "label": "Sonnet 5.5"}],
            },
        }
        result = add_picker_entry(settings)
        assert result["modelPicker"]["replaceBuiltInOptions"] is False
        assert all(
            not row["model"].startswith("ug-auto") for row in result["modelPicker"]["options"]
        )
        assert result["modelOverrides"] == {auto_variant({"model": sonnet}): sonnet}

    def test_picker_is_configured_recognizes_only_installed_auto_modes(self):
        from ucode.agents.claude_auto import (
            add_picker_entry,
            picker_has_auto_row,
            picker_is_configured,
        )

        sonnet = "system.ai.claude-sonnet-5-5"
        static = add_picker_entry(
            {
                "availableModels": [sonnet],
                "modelPicker": {
                    "replaceBuiltInOptions": True,
                    "options": [{"model": sonnet, "label": "Sonnet"}],
                },
            },
            static_auto_row=True,
        )
        assert picker_has_auto_row(static) is True
        assert picker_is_configured(static) is True
        # A foreign replacement picker without the Auto row never counts as configured.
        foreign = {
            "modelPicker": {
                "replaceBuiltInOptions": True,
                "options": [{"model": sonnet, "label": "Sonnet"}],
            },
            "modelOverrides": {f"ug-auto-{sonnet}": sonnet},
        }
        assert picker_has_auto_row(foreign) is False
        assert picker_is_configured(foreign) is False
        # The custom-slot mode keeps being recognized.
        custom = add_picker_entry({"modelPicker": {"options": [{"model": sonnet}]}})
        assert picker_has_auto_row(custom) is False
        assert picker_is_configured(custom) is True
        # Without any Auto provision neither mode is configured.
        assert picker_is_configured({"modelPicker": {"options": [{"model": sonnet}]}}) is False

    @staticmethod
    def _recorded_picker() -> dict | None:
        return managed_files.managed_file_snapshots("claude", json.loads).ug_picker

    def _configure_saved(
        self, monkeypatch, *, saved, explicit=False, managed_deny=None, **state_extra
    ):
        private_writes: list = []
        managed_writes: list = []
        existing = {}
        if managed_deny is not None:
            existing[str(FAKE_MANAGED_PATH)] = {"permissions": {"deny": list(managed_deny)}}
        self._patch(monkeypatch, private_writes, managed_writes, existing)
        monkeypatch.setattr(claude, "explicit_managed_writes", lambda: explicit)
        state = {"workspace": WS, "codex_models": ["databricks-gpt-5"], **state_extra}
        if saved is not None:
            state[claude.CLAUDE_SERVER_SIDE_WEB_SEARCH_STATE_KEY] = saved
        claude.write_tool_config(state, "databricks-claude-sonnet-4")
        managed = json.loads(managed_writes[0][1]) if managed_writes else {}
        return private_writes[0][1], managed


class TestRegisterWebSearchMcp:
    @pytest.fixture(autouse=True)
    def isolate_mcp_config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))

    @pytest.mark.parametrize("binary", ["ug", "ucode.exe", "ug.EXE"])
    def test_recognizes_its_own_entry_whatever_the_binary_case(self, binary):
        entry = claude._web_search_mcp_entry(WS, "search-model", "workspace-profile")
        entry["command"] = f"/opt/bin/{binary}"

        assert claude._generated_search_entry(entry)


class TestClaudeLaunch:
    @pytest.fixture(autouse=True)
    def _isolated_launch_settings(self, monkeypatch, tmp_path):
        # Cache I/O is exercised separately by TestGatewayModelsCache.
        monkeypatch.setattr(claude, "_refresh_gateway_models_cache", Mock())
        monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "ucode-settings.json")
        monkeypatch.setattr(claude, "CLAUDE_USER_SETTINGS_PATH", tmp_path / "settings.json")
        monkeypatch.setattr(claude, "_managed_settings_path", lambda: tmp_path / "managed.json")

    @pytest.fixture(autouse=True)
    def _claude_on_windows_path(self, monkeypatch):
        if sys.platform != "win32":
            return
        # Windows resolves Claude through PATH; keep the bare name so argv stays host-independent.
        which = claude.shutil.which
        monkeypatch.setattr(
            claude.shutil,
            "which",
            lambda name, *args, **kwargs: (
                name if name == "claude" else which(name, *args, **kwargs)
            ),
        )


class TestGatewayModelsCache:
    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch, tmp_path):
        monkeypatch.setenv(claude.GATEWAY_MODEL_DISCOVERY_ENV_VAR, "1")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "custom-claude"))
        monkeypatch.setattr(claude, "_resolve_launch_binary", lambda binary: binary)
        monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "settings.json")
        monkeypatch.setattr(claude, "get_databricks_token", Mock(return_value="token"))
        monkeypatch.setattr(claude, "exec_or_spawn", Mock())
        self.cache_path = tmp_path / "custom-claude/cache/gateway-models.json"
        self.models = [{"id": "claude-new", "display_name": "New Claude"}]
        self.fetch = Mock(return_value=(self.models, None))
        monkeypatch.setattr(claude, "fetch_anthropic_gateway_models", self.fetch)

    def test_fetch_failure_warns_and_launches_with_existing_cache(self, capsys):
        claude.write_json_file(self.cache_path, {"models": ["existing"]})
        self.fetch.return_value = (None, "HTTP 503")
        claude.launch({"workspace": WS}, [], options=LaunchOptions())
        claude.exec_or_spawn.assert_called_once()
        assert json.loads(self.cache_path.read_text()) == {"models": ["existing"]}
        assert "Couldn't refresh Claude's model list before launch: HTTP 503" in (
            capsys.readouterr().out
        )


class TestBuildClaudeArgv:
    def _write_user_mcp(self, tmp_path, monkeypatch, servers):
        config = tmp_path / ".claude.json"
        config.write_text(json.dumps({"mcpServers": servers, "projects": {"/r": {"x": 1}}}))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr(claude, "CLAUDE_SETTINGS_PATH", tmp_path / "ucode-settings.json")


class TestWriteUserMcpServers:
    """Batched user-scope `mcpServers` writes for the workspace-managed reconcile path."""

    def test_always_load_entry_shape(self):
        entry = claude.user_stdio_mcp_entry(["ug", "mcp-proxy", "u"], always_load=True)
        assert entry == {
            "type": "stdio",
            "command": "ug",
            "args": ["mcp-proxy", "u"],
            "alwaysLoad": True,
        }

    @pytest.fixture(autouse=True)
    def _clear_config_dir_env(self, monkeypatch):
        # Constant-based tests must not be perturbed by an ambient CLAUDE_CONFIG_DIR.
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


class TestEnsureHooksModulesGate:
    """Launch forces Claude Code's mods rollout gate on in `.claude.json`."""


class TestAutoConfigurationCleanup:
    @pytest.fixture
    def files(self, tmp_path, monkeypatch):
        import ucode.config_io as config_io

        monkeypatch.setattr(config_io, "_dry_run", False)
        managed = tmp_path / "managed.json"
        private = claude.CLAUDE_SETTINGS_PATH
        native = claude.CLAUDE_USER_SETTINGS_PATH
        private.parent.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(claude, "_managed_settings_path", lambda: managed)
        monkeypatch.setattr(
            claude,
            "reconcile_privileged_files",
            lambda files, **kw: [path.write_text(text) for path, text in files.items()],
        )
        return managed, private, native

    def test_configure_default_version_is_the_launch_default(self):
        from ucode.smart_routing import config

        assert config.with_default_version({})["SMART_ROUTER_CONFIG_VERSION"] == (
            config.DEFAULT_ENABLED_VERSION
        )
        assert config.DEFAULT_ENABLED_VERSION == config.SUBAGENT_ORCH_V0_BLIND_SUBAGENT_MODEL
        explicit = {"SMART_ROUTER_CONFIG_VERSION": config.SUBAGENT_ORCH_V0}
        assert config.with_default_version(explicit) == explicit
