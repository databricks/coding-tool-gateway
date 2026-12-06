"""Tests for agents/antigravity.py."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from ucode import gateway_proxy
from ucode.agents import antigravity
from ucode.agents.args import LaunchOptions
from ucode.constants import MODEL_PROVIDER_SERVICE_HEADER

WS = "https://example.databricks.com"

GEMINI_MODELS = [
    "system.ai.gemini-4-argon",
    "system.ai.gemini-3-8-flash",
    "system.ai.gemini-3-5-flash-lite",
    "system.ai.gemini-3-1-flash-image",
    "system.ai.gemini-3-1-pro",
    "system.ai.gemini-3-flash",
    "system.ai.gemini-3-pro-image",
]


def _state(**extra) -> dict:
    return {"workspace": WS, "profile": "p", "gemini_models": list(GEMINI_MODELS), **extra}


class TestSpec:
    def test_binary_and_display(self):
        assert antigravity.SPEC["binary"] == "agy"
        assert antigravity.SPEC["display"] == "Antigravity CLI"


class TestModelNames:
    @pytest.mark.parametrize(
        ("databricks", "expected"),
        [
            ("system.ai.gemini-3-8-flash", "gemini-3.8-flash"),
            ("system.ai.gemini-4-argon", "gemini-4-argon"),
            ("system.ai.gemini-3-5-flash-lite", "gemini-3.5-flash-lite"),
            ("system.ai.gemini-3-1-pro", "gemini-3.1-pro-preview"),
            ("system.ai.gemini-3-1-flash-lite", "gemini-3.1-flash-lite-preview"),
            ("system.ai.gemini-3-flash", "gemini-3-flash-preview"),
            ("databricks-gemini-3-7-flash", "gemini-3.7-flash"),
            ("main.models.gemini-3-6-flash", "gemini-3.6-flash"),
            # A provider service's targets already use Google's names.
            ("gemini-3.1-pro-preview", "gemini-3.1-pro-preview"),
        ],
    )
    def test_maps_databricks_ids_to_google_names(self, databricks, expected):
        assert antigravity.agy_model_name(databricks) == expected

    def test_catalog_drops_image_models_and_keeps_newest_first(self):
        catalog = antigravity.model_catalog(_state())

        assert list(catalog) == [
            "gemini-4-argon",
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-pro-preview",
            "gemini-3-flash-preview",
        ]
        assert catalog["gemini-3.8-flash"] == "system.ai.gemini-3-8-flash"

    def test_catalog_keeps_first_endpoint_for_a_shared_name(self):
        state = _state(gemini_models=["system.ai.gemini-3-8-flash", "databricks-gemini-3-8-flash"])

        assert antigravity.model_catalog(state) == {
            "gemini-3.8-flash": "system.ai.gemini-3-8-flash"
        }

    def test_catalog_under_provider_is_the_pinned_target(self):
        state = _state(**{antigravity.PROVIDER_MODEL_STATE_KEY: "gemini-3.1-pro-preview"})

        assert antigravity.model_catalog(state, "cat.sch.svc") == {
            "gemini-3.1-pro-preview": "gemini-3.1-pro-preview"
        }

    def test_catalog_empty_without_gemini_models(self):
        assert antigravity.model_catalog({"workspace": WS}) == {}

    def test_default_model_is_newest_databricks_model(self):
        assert antigravity.default_model(_state()) == "system.ai.gemini-4-argon"

    @pytest.mark.parametrize(
        ("requested", "expected"),
        [
            ("system.ai.gemini-3-8-flash", "gemini-3.8-flash"),
            ("gemini-3.8-flash", "gemini-3.8-flash"),
            ("gemini-3.8-flash-high", "gemini-3.8-flash-high"),
            # A preview model's tiers drop `-preview` (`agy models` lists only this id).
            ("gemini-3.1-pro-low-thinking", "gemini-3.1-pro-low-thinking"),
        ],
    )
    def test_launch_model_accepts_databricks_id_name_or_variant(self, requested, expected):
        catalog = antigravity.model_catalog(_state())

        assert antigravity._resolve_launch_model(requested, catalog) == expected

    def test_unknown_launch_model_is_actionable(self):
        catalog = antigravity.model_catalog(_state())

        with pytest.raises(RuntimeError, match="not configured.*ug configure --agent antigravity"):
            antigravity._resolve_launch_model("system.ai.claude-sonnet-5-5", catalog)


class TestRequestRewrites:
    def test_rewrites_model_in_gemini_path(self):
        catalog = {"gemini-3.8-flash": "system.ai.gemini-3-8-flash"}

        path = antigravity.rewrite_model_path(
            "/ai-gateway/gemini/v1beta/models/gemini-3.8-flash:streamGenerateContent?alt=sse",
            catalog,
        )

        assert path == (
            "/ai-gateway/gemini/v1beta/models/system.ai.gemini-3-8-flash"
            ":streamGenerateContent?alt=sse"
        )

    def test_leaves_unknown_model_and_other_paths_alone(self):
        catalog = {"gemini-3.8-flash": "system.ai.gemini-3-8-flash"}
        unknown = "/ai-gateway/gemini/v1beta/models/other:generateContent"

        assert antigravity.rewrite_model_path(unknown, catalog) == unknown
        assert antigravity.rewrite_model_path("/ai-gateway/gemini/v1beta/x", catalog) == (
            "/ai-gateway/gemini/v1beta/x"
        )

    def test_drops_include_thoughts_when_thinking_is_off(self):
        body = json.dumps(
            {
                "contents": [],
                "generationConfig": {
                    "maxOutputTokens": 10,
                    "thinkingConfig": {"includeThoughts": True, "thinkingBudget": 0},
                },
            }
        ).encode()

        rewritten = json.loads(
            antigravity.rewrite_request_body("/ai-gateway/gemini/v1beta/m", body)
        )

        assert rewritten["generationConfig"] == {
            "maxOutputTokens": 10,
            "thinkingConfig": {"thinkingBudget": 0},
        }

    @pytest.mark.parametrize(
        "body",
        [
            {
                "generationConfig": {
                    "thinkingConfig": {"includeThoughts": True, "thinkingBudget": -1}
                }
            },
            {"generationConfig": {"thinkingConfig": {"thinkingBudget": 0}}},
            {"contents": []},
        ],
    )
    def test_keeps_thinking_requests_byte_identical(self, body):
        raw = json.dumps(body).encode()

        assert antigravity.rewrite_request_body("/ai-gateway/gemini/v1beta/m", raw) is raw

    @pytest.mark.parametrize(
        ("model", "thinking"),
        [
            ("gemini-4-carbon", {"includeThoughts": True, "thinkingBudget": 0}),
            ("system.ai.gemini-4-carbon", {"includeThoughts": True, "thinkingBudget": -1}),
            ("gemini-4-carbon", {"thinkingBudget": 1024}),
        ],
    )
    def test_drops_thinking_budget_for_gemini_4(self, model, thinking):
        # Gemini 4 rejects any thinkingBudget ("Use thinking level instead") but accepts the rest.
        body = json.dumps({"generationConfig": {"thinkingConfig": thinking}}).encode()
        path = f"/ai-gateway/gemini/v1beta/models/{model}:streamGenerateContent"

        rewritten = json.loads(antigravity.rewrite_request_body(path, body))

        expected = {k: v for k, v in thinking.items() if k != "thinkingBudget"}
        assert rewritten["generationConfig"]["thinkingConfig"] == expected

    def test_keeps_thinking_budget_for_gemini_3(self):
        raw = json.dumps(
            {
                "generationConfig": {
                    "thinkingConfig": {"includeThoughts": True, "thinkingBudget": 64}
                }
            }
        ).encode()
        path = "/ai-gateway/gemini/v1beta/models/gemini-3.8-flash:streamGenerateContent"

        assert antigravity.rewrite_request_body(path, raw) is raw

    def test_keeps_non_json_bodies(self):
        assert antigravity.rewrite_request_body("/ai-gateway/gemini/x", b"not json") == b"not json"


class TestProxyHeaders:
    def test_provider_routes_by_header(self):
        headers = antigravity.proxy_headers("cat.sch.svc")

        assert headers[MODEL_PROVIDER_SERVICE_HEADER] == "cat.sch.svc"


class TestRuntimeEnv:
    def test_model_arg_is_added_or_replaced(self):
        assert antigravity._with_model_arg(["-p", "hi"], "gemini-3.8-flash-high") == [
            "--model",
            "gemini-3.8-flash-high",
            "-p",
            "hi",
        ]
        assert antigravity._with_model_arg(["--model", "x", "-p", "hi"], "y") == [
            "--model",
            "y",
            "-p",
            "hi",
        ]
        assert antigravity._with_model_arg(["--model=x"], "y") == ["--model=y"]


# `agy models` in gateway mode, captured from agy 1.4.9.
AGY_MODELS_OUTPUT = (
    "gemini-4-argon-high\tGemini 4 Argon (High)\n"
    "gemini-4-argon-low\tGemini 4 Argon (Low)\n"
    "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
    "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
    "gemini-3.5-flash-lite\tgemini-3.5-flash-lite\n"
    "gemini-3.1-pro-low-thinking\tGemini 3.1 Pro (Low)\n"
)


class TestCatalogName:
    def test_variant_belongs_to_the_longest_matching_name(self):
        catalog = {"gemini-3.5-flash": "a", "gemini-3.5-flash-lite": "b"}

        assert antigravity._catalog_name("gemini-3.5-flash-lite-high", catalog) == (
            "gemini-3.5-flash-lite"
        )
        assert antigravity._catalog_name("gemini-3.5-flash-high", catalog) == "gemini-3.5-flash"

    def test_preview_model_tier_belongs_to_the_preview_name(self):
        catalog = antigravity.model_catalog(_state())

        assert antigravity._catalog_name("gemini-3.1-pro-low-thinking", catalog) == (
            "gemini-3.1-pro-preview"
        )


class TestWriteToolConfig:
    def test_revert_deletes_a_file_ug_created_when_nothing_else_was_added(self):
        antigravity.write_tool_config(_state(), None)
        assert antigravity.AGY_SKILLS_CREATED_MARKER.exists()

        assert antigravity.revert_skills_config() is True

        assert not antigravity.AGY_SKILLS_CONFIG_PATH.exists()
        assert not antigravity.AGY_SKILLS_CREATED_MARKER.exists()

    def test_revert_keeps_a_file_ug_created_once_the_user_adds_to_it(self):
        antigravity.write_tool_config(_state(), None)
        config = json.loads(antigravity.AGY_SKILLS_CONFIG_PATH.read_text())
        config["entries"].append({"path": "/later"})
        antigravity.AGY_SKILLS_CONFIG_PATH.write_text(json.dumps(config))

        antigravity.revert_skills_config()

        assert json.loads(antigravity.AGY_SKILLS_CONFIG_PATH.read_text()) == {
            "entries": [{"path": "/later"}]
        }

    def test_provider_persists_routing_and_target(self):
        state = antigravity.write_tool_config(
            _state(), "gemini-3.1-pro-preview", provider="cat.sch.svc"
        )

        assert state["provider_services"]["antigravity"] == "cat.sch.svc"
        assert antigravity.persisted_provider_model(state) == "gemini-3.1-pro-preview"

    def test_databricks_model_is_not_persisted(self):
        state = antigravity.write_tool_config(_state(), "system.ai.gemini-3-8-flash")

        assert antigravity.persisted_provider_model(state) is None


class TestMcpConfig:
    def test_stdio_entry_matches_agy_mcp_add(self):
        assert antigravity.build_mcp_server_entry(["/bin/ug", "mcp-proxy", "--url", "u"]) == {
            "command": "/bin/ug",
            "args": ["mcp-proxy", "--url", "u"],
            "disabled": False,
        }

    def test_write_and_remove_keep_other_servers(self):
        path = antigravity.AGY_MCP_CONFIG_PATH
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"mcpServers": {"mine": {"serverUrl": "https://x"}}}))

        assert antigravity.write_mcp_server_config("ug-sql", ["/bin/ug", "mcp-proxy"]) is False
        assert antigravity.write_mcp_server_config("ug-sql", ["/bin/ug", "mcp-proxy"]) is True
        servers = json.loads(path.read_text())["mcpServers"]
        assert set(servers) == {"mine", "ug-sql"}

        assert antigravity.remove_mcp_server_config("ug-sql") is True
        assert antigravity.remove_mcp_server_config("ug-sql") is False
        assert set(json.loads(path.read_text())["mcpServers"]) == {"mine"}

    def test_batched_writer_reports_removed_names(self):
        antigravity.write_user_mcp_servers({"a": {"command": "x"}, "b": {"command": "y"}}, set())

        removed = antigravity.write_user_mcp_servers({}, {"a", "missing"})

        assert removed == {"a"}


class TestLaunch:
    def _launch(self, monkeypatch, state, tool_args, options=None):
        captured: dict = {}
        options = options or LaunchOptions()

        def fake_proxy(workspace, token_provider, **kwargs):
            captured["proxy"] = {"workspace": workspace, **kwargs}
            server = MagicMock()
            server.server_address = ("127.0.0.1", 4321)
            return server, MagicMock(), MagicMock()

        def fake_popen(argv, env):
            captured["argv"] = argv
            captured["env"] = env
            proc = MagicMock()
            proc.wait.return_value = 0
            return proc

        monkeypatch.setattr(gateway_proxy, "start_gateway_auth_proxy", fake_proxy)
        monkeypatch.setattr(antigravity.subprocess_cross_os, "popen", fake_popen)
        monkeypatch.setattr(antigravity, "resolve_binary", lambda: "/opt/bin/agy")
        monkeypatch.setattr(
            antigravity,
            "_selection_id",
            lambda binary, env, model, catalog: (
                "gemini-3.1-pro-low-thinking" if model == "gemini-3.1-pro-preview" else model
            ),
        )
        with pytest.raises(SystemExit) as exc:
            antigravity.launch(state, tool_args, options=options)
        assert exc.value.code == 0
        return captured

    def _failing_launch(self, monkeypatch, wait=None, popen_error=None):
        server, cache, client = MagicMock(), MagicMock(), MagicMock()
        server.server_address = ("127.0.0.1", 4321)
        monkeypatch.setattr(
            gateway_proxy, "start_gateway_auth_proxy", lambda *a, **k: (server, cache, client)
        )

        def fake_popen(argv, env):
            if popen_error is not None:
                raise popen_error
            proc = MagicMock()
            proc.wait.side_effect = wait
            return proc

        monkeypatch.setattr(antigravity.subprocess_cross_os, "popen", fake_popen)
        monkeypatch.setattr(antigravity, "resolve_binary", lambda: "/opt/bin/agy")
        return server, cache, client

    @staticmethod
    def _assert_proxy_stopped(server, cache, client):
        cache.stop.assert_called_once()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        client.close.assert_called_once()

    def test_no_gemini_models_is_actionable(self):
        with pytest.raises(RuntimeError, match="No Gemini model is available"):
            antigravity.launch({"workspace": WS}, [], options=LaunchOptions())
