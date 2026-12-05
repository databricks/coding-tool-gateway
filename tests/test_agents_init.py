"""Tests for agents/__init__.py — registry, dispatchers, normalize_tool."""

from __future__ import annotations

from contextlib import nullcontext

import pytest

import ucode.agents as agents_mod
from ucode import managed_files
from ucode.agents import (
    DEFAULT_TOOL,
    TOOL_SPECS,
    check_gateway_endpoint,
    default_model_for_tool,
    explicit_model_arg_value,
    normalize_tool,
    resolve_launch_model,
)
from ucode.agents.args import has_explicit_model_arg


class TestModelArgumentParsing:
    @pytest.mark.parametrize(
        ("tool_args", "expected"),
        [
            ([], None),
            (["--model", "model-a"], "model-a"),
            (["-m", "model-a"], "model-a"),
            (["--model=model-a"], "model-a"),
            (["--model", "model-a", "--model=model-b"], "model-b"),
            (["--model", "model-a", "--", "--model", "model-b"], "model-a"),
            (["--", "--model", "model-a"], None),
            (["--model", "--other"], None),
        ],
    )
    def test_explicit_model_arg_value(self, tool_args, expected):
        assert explicit_model_arg_value(tool_args) == expected

    def test_has_explicit_model_arg_stops_at_harness_separator(self):
        assert has_explicit_model_arg(["--", "--model", "model-a"]) is False
        assert has_explicit_model_arg(["--model", "model-a", "--", "--model", "model-b"])


class TestToolSpecs:
    def test_all_tools_present(self):
        assert set(TOOL_SPECS) == {
            "codex",
            "claude",
            "gemini",
            "opencode",
            "kilo",
            "copilot",
            "pi",
            "antigravity",
        }

    def test_each_spec_has_required_keys(self):
        required = {"binary", "package", "display", "config_path", "backup_path"}
        for tool, spec in TOOL_SPECS.items():
            missing = required - set(spec)
            assert not missing, f"{tool} spec missing: {missing}"

    def test_default_tool_is_codex(self):
        assert DEFAULT_TOOL == "codex"


class TestNormalizeTool:
    @pytest.mark.parametrize(
        "alias,expected",
        [
            ("codex", "codex"),
            ("claude", "claude"),
            ("claude-code", "claude"),
            ("gemini", "gemini"),
            ("gemini-cli", "gemini"),
            ("opencode", "opencode"),
            ("copilot", "copilot"),
            ("pi", "pi"),
            ("CODEX", "codex"),
            ("  Claude  ", "claude"),
        ],
    )
    def test_known_aliases(self, alias, expected):
        assert normalize_tool(alias) == expected

    def test_unknown_raises(self):
        with pytest.raises(RuntimeError, match="Unsupported"):
            normalize_tool("unknown-agent")


class TestCheckGatewayEndpoint:
    def test_claude_available_when_models_present(self):
        assert check_gateway_endpoint({"claude_models": {"sonnet": "s4"}}, "claude") is True

    def test_claude_unavailable_when_no_models(self):
        assert check_gateway_endpoint({"claude_models": {}}, "claude") is False
        assert check_gateway_endpoint({}, "claude") is False

    def test_codex_available(self):
        assert check_gateway_endpoint({"codex_models": ["model-a"]}, "codex") is True

    def test_gemini_available(self):
        assert check_gateway_endpoint({"gemini_models": ["gemini-2"]}, "gemini") is True

    def test_opencode_available(self):
        state = {"opencode_models": {"anthropic": ["claude-sonnet"]}}
        assert check_gateway_endpoint(state, "opencode") is True

    def test_copilot_available_with_claude(self):
        state = {"claude_models": {"sonnet": "system.ai.claude-sonnet-4-6"}}
        assert check_gateway_endpoint(state, "copilot") is True

    def test_copilot_available_with_codex(self):
        assert check_gateway_endpoint({"codex_models": ["system.ai.gpt-5-4"]}, "copilot") is True

    def test_copilot_unavailable_with_only_gemini(self):
        # Gemini is intentionally excluded from Copilot.
        assert check_gateway_endpoint({"gemini_models": ["g"]}, "copilot") is False

    def test_copilot_unavailable_when_no_models(self):
        assert check_gateway_endpoint({}, "copilot") is False

    def test_pi_available_with_claude(self):
        assert check_gateway_endpoint({"claude_models": {"sonnet": "s4"}}, "pi") is True

    def test_pi_available_with_codex(self):
        assert check_gateway_endpoint({"codex_models": ["m"]}, "pi") is True

    def test_pi_available_with_gemini(self):
        assert check_gateway_endpoint({"gemini_models": ["gemini-2"]}, "pi") is True

    def test_pi_unavailable_when_no_models(self):
        assert check_gateway_endpoint({}, "pi") is False


class TestDefaultModelForTool:
    def test_codex_returns_none_without_a_configured_model(self):
        models = ["databricks-gpt-5", "databricks-gpt-5-5"]
        assert default_model_for_tool("codex", {"codex_models": models}) is None

    def test_codex_returns_none_when_no_models(self):
        assert default_model_for_tool("codex", {}) is None

    def test_claude_prefers_opus(self):
        state = {"claude_models": {"sonnet": "s4", "opus": "o4", "haiku": "h4"}}
        assert default_model_for_tool("claude", state) == "o4"

    def test_claude_falls_back_to_sonnet(self):
        state = {"claude_models": {"sonnet": "s4"}}
        assert default_model_for_tool("claude", state) == "s4"

    def test_claude_falls_back_to_haiku(self):
        state = {"claude_models": {"haiku": "h4"}}
        assert default_model_for_tool("claude", state) == "h4"

    def test_claude_returns_none_when_no_models(self):
        assert default_model_for_tool("claude", {}) is None

    def test_gemini_returns_first_model(self):
        state = {"gemini_models": ["gemini-2", "gemini-1"]}
        assert default_model_for_tool("gemini", state) == "gemini-2"

    def test_gemini_returns_none_when_no_models(self):
        assert default_model_for_tool("gemini", {}) is None

    def test_opencode_prefers_anthropic(self):
        state = {"opencode_models": {"anthropic": ["claude-sonnet"], "gemini": ["gemini-2"]}}
        assert default_model_for_tool("opencode", state) == "claude-sonnet"

    def test_opencode_falls_back_to_gemini(self):
        state = {"opencode_models": {"gemini": ["gemini-2"]}}
        assert default_model_for_tool("opencode", state) == "gemini-2"

    def test_pi_prefers_claude_opus(self):
        state = {"claude_models": {"opus": "o4", "sonnet": "s4"}, "codex_models": ["c"]}
        assert default_model_for_tool("pi", state) == "o4"

    def test_pi_falls_back_to_codex(self):
        state = {"claude_models": {}, "codex_models": ["c1"]}
        assert default_model_for_tool("pi", state) == "c1"

    def test_pi_falls_back_to_gemini(self):
        state = {"claude_models": {}, "codex_models": [], "gemini_models": ["gemini-2"]}
        assert default_model_for_tool("pi", state) == "gemini-2"

    def test_pi_returns_none_when_no_models(self):
        assert default_model_for_tool("pi", {}) is None


class TestResolveLaunchModel:
    def test_codex_default_model_used_when_no_explicit(self):
        state = {"codex_models": ["databricks-gpt-5"]}
        _, model = resolve_launch_model("codex", state, None)
        assert model is None

    def test_explicit_model_used_when_provided(self):
        _, model = resolve_launch_model("claude", {}, "my-model")
        assert model == "my-model"

    def test_default_model_used_when_no_explicit(self):
        state = {"claude_models": {"sonnet": "s4"}}
        _, model = resolve_launch_model("claude", state, None)
        assert model == "s4"

    def test_raises_when_no_models_available(self):
        with pytest.raises(RuntimeError, match="No models available"):
            resolve_launch_model("claude", {}, None)


class TestResolveProviderModels:
    _STATE = {"workspace": "https://ws.databricks.com", "profile": None}

    def _patch(self, monkeypatch, service, error):
        monkeypatch.setattr(agents_mod, "get_databricks_token", lambda w, p: "token")
        monkeypatch.setattr(
            agents_mod, "resolve_provider_service", lambda t, n, w, tok: (service, error)
        )

    def test_none_provider_returns_none(self):
        models, error, relayed = agents_mod.resolve_provider_models("claude", self._STATE, None)
        assert (models, error, relayed) == (None, None, False)


class TestPersistedModelLocation:
    _STATE = {"workspace": "https://ws.databricks.com", "profile": None}

    def _capture(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            agents_mod,
            "configure_tool",
            lambda tool, state, model=None, **kw: calls.append((tool, kw)) or state,
        )
        monkeypatch.setattr(agents_mod, "save_state", lambda state: None)
        monkeypatch.setattr(agents_mod, "managed_write_batch", lambda *_a: nullcontext())
        return calls

    def test_gemini_ignores_saved_location(self):
        state = {**self._STATE, "model_locations": {"gemini": "main.models"}}
        assert agents_mod._persisted_model_location("gemini", state, None) is None


@pytest.mark.parametrize("tool", ["claude", "opencode", "copilot", "pi"])
def test_fable_only_workspace_has_a_default(tool):
    state = {
        "claude_models": {"fable": "system.ai.claude-fable-5"},
        "opencode_models": {"anthropic": ["system.ai.claude-fable-5"]},
    }
    assert check_gateway_endpoint(state, tool)
    assert default_model_for_tool(tool, state) == "system.ai.claude-fable-5"


@pytest.mark.parametrize("tool", ["copilot", "pi"])
def test_fable_does_not_displace_existing_default(tool):
    state = {
        "claude_models": {"fable": "system.ai.claude-fable-5"},
        "codex_models": ["system.ai.gpt-5-4"],
    }
    assert default_model_for_tool(tool, state) == "system.ai.gpt-5-4"


class TestConfiguredPaths:
    def test_appends_os_managed_file_recorded_in_state(self):
        from ucode.agents import configured_paths
        from ucode.agents.codex import CODEX_CONFIG_PATH

        state = {"managed_file_fingerprints": {"codex": {"path": "/etc/codex/managed_config.toml"}}}
        paths = configured_paths("codex", state)
        assert str(CODEX_CONFIG_PATH).replace(str(CODEX_CONFIG_PATH.home()), "~", 1) in paths
        assert "/etc/codex/managed_config.toml" in paths


class TestConfigureToolUserScope:
    def test_managed_config_blocks_user_scope(self):
        managed_files.set_config_scope("user")
        with pytest.raises(
            RuntimeError,
            match=r"--user.*publishes a managed config.*without --user.*administrator.*--global",
        ) as excinfo:
            agents_mod.refuse_user_scope_over_managed_config("https://ws.example.com", {"x": 1})
        # `--global` writes only machine-wide settings now, so it is no longer the default.
        assert "the default" not in str(excinfo.value)

    @pytest.mark.parametrize("scope", ["user", "global"])
    def test_no_managed_config_does_not_block(self, scope):
        managed_files.set_config_scope(scope)
        agents_mod.refuse_user_scope_over_managed_config("https://ws.example.com", None)

    def test_global_scope_does_not_block_managed_config(self):
        managed_files.set_config_scope("global")
        agents_mod.refuse_user_scope_over_managed_config("https://ws.example.com", {"x": 1})


class TestAntigravityDispatch:
    _STATE = {"workspace": "https://ws.databricks.com", "profile": None}

    @pytest.mark.parametrize("alias", ["antigravity", "agy", "Antigravity-CLI"])
    def test_aliases_normalize(self, alias):
        assert agents_mod.normalize_tool(alias) == "antigravity"

    def test_available_only_with_agent_capable_gemini_models(self):
        assert agents_mod.check_gateway_endpoint(
            {"gemini_models": ["system.ai.gemini-3-8-flash"]}, "antigravity"
        )
        assert not agents_mod.check_gateway_endpoint(
            {"gemini_models": ["system.ai.gemini-3-pro-image"]}, "antigravity"
        )
