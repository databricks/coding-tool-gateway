"""Tests for the overlay OpenCode and Kilo render into their config file.

They pin render_overlay and _oss_model_overlay on both agents: the headers each provider and
model carries, which models get token limits, and the names the wrappers look up when called."""

from __future__ import annotations

import copy
from unittest.mock import patch

import pytest

from ucode.agents import kilo, opencode
from ucode.workspace import activate

WS = "https://example.databricks.com"
SHARED = "https://acme.cloud.databricks.com"
WSID = "111"
SELECTOR = {"X-Databricks-Org-Id": WSID, "X-Databricks-Workspace-Id": WSID}
TAGS = '{"team":"infra"}'
TAGS_HEADER = "Databricks-Ai-Gateway-Request-Tags"

# (module, product name in the User-Agent)
AGENTS = [
    pytest.param(opencode, "opencode", id="opencode"),
    pytest.param(kilo, "kilo", id="kilo"),
]

BASE_URLS = {
    "anthropic": f"{WS}/ai-gateway/anthropic/v1",
    "gemini": f"{WS}/ai-gateway/gemini/v1beta",
    "oss": f"{WS}/ai-gateway/mlflow/v1",
}
ALL_MODELS = {
    "anthropic": ["claude-a", "claude-b"],
    "gemini": ["gemini-a"],
    "oss": ["system.ai.glm-5-2", "system.ai.kimi-k2-7-code"],
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("AI_GATEWAY_REQUEST_TAGS", raising=False)
    yield
    activate(None, None)


def _pin_versions(monkeypatch, module):
    monkeypatch.setattr(module, "ug_version", lambda: "1.2.3")
    monkeypatch.setattr(module, "agent_version", lambda binary: "4.5.6")


def _ua(product: str) -> str:
    from ucode.telemetry import client_platform

    return f"ucode/1.2.3 {product}/4.5.6 {client_platform()}"


@pytest.mark.parametrize(("agent", "product"), AGENTS)
class TestWholeOverlay:
    def test_all_three_providers_exactly(self, agent, product, monkeypatch):
        _pin_versions(monkeypatch, agent)
        monkeypatch.setenv("AI_GATEWAY_REQUEST_TAGS", TAGS)
        headers = {"User-Agent": _ua(product), TAGS_HEADER: TAGS}
        auth = {"Authorization": "Bearer tok"}

        overlay, keys = agent.render_overlay("claude-b", "tok", BASE_URLS, ALL_MODELS)

        assert overlay == {
            "model": "databricks-anthropic/claude-b",
            "provider": {
                "databricks-anthropic": {
                    "npm": "@ai-sdk/anthropic",
                    "options": {
                        "baseURL": BASE_URLS["anthropic"],
                        "apiKey": "tok",
                        "headers": auth,
                    },
                    "models": {
                        name: {"headers": headers, "options": {"toolStreaming": False}}
                        for name in ("claude-a", "claude-b")
                    },
                },
                "databricks-google": {
                    "npm": "@ai-sdk/google",
                    "options": {"baseURL": BASE_URLS["gemini"], "apiKey": "tok", "headers": auth},
                    "models": {"gemini-a": {"headers": headers}},
                },
                "databricks-oss": {
                    "npm": "@ai-sdk/openai",
                    "options": {"baseURL": BASE_URLS["oss"], "apiKey": "tok", "headers": auth},
                    "models": {
                        "system.ai.glm-5-2": {
                            "headers": headers,
                            "limit": {"context": 200000, "output": 25000},
                        },
                        "system.ai.kimi-k2-7-code": {"headers": headers},
                    },
                },
            },
        }
        assert keys == [
            ["model"],
            ["provider", "databricks-anthropic"],
            ["provider", "databricks-google"],
            ["provider", "databricks-oss"],
        ]

    def test_no_models_gives_only_the_model_key(self, agent, product):
        overlay, keys = agent.render_overlay("m", "tok", BASE_URLS, {})

        assert overlay == {"model": "m"}
        assert keys == [["model"]]

    def test_missing_and_empty_buckets_are_skipped(self, agent, product):
        models = {"anthropic": None, "gemini": [], "unknown": ["x"], "oss": ["system.ai.k"]}

        overlay, keys = agent.render_overlay("m", "tok", BASE_URLS, models)

        assert list(overlay["provider"]) == ["databricks-oss"]
        assert keys == [["model"], ["provider", "databricks-oss"]]

    @pytest.mark.parametrize("bucket", ["anthropic", "gemini", "oss"])
    def test_a_provider_with_models_needs_its_base_url(self, agent, product, bucket):
        other_urls = {name: url for name, url in BASE_URLS.items() if name != bucket}

        with pytest.raises(KeyError, match=bucket):
            agent.render_overlay("m", "tok", other_urls, {bucket: ["x"]})

    def test_does_not_change_its_arguments(self, agent, product):
        urls, models = copy.deepcopy(BASE_URLS), copy.deepcopy(ALL_MODELS)

        agent.render_overlay("claude-a", "tok", urls, models)

        assert urls == BASE_URLS
        assert models == ALL_MODELS

    def test_model_selector_follows_the_provider_that_lists_it(self, agent, product):
        pick = {
            "gemini-a": "databricks-google/gemini-a",
            "system.ai.kimi-k2-7-code": "databricks-oss/system.ai.kimi-k2-7-code",
            "databricks-oss/other": "databricks-oss/other",
            "unlisted": "unlisted",
        }
        for model, selector in pick.items():
            overlay, _ = agent.render_overlay(model, "tok", BASE_URLS, ALL_MODELS)
            assert overlay["model"] == selector

    def test_user_agent_uses_the_installed_version_of_its_own_binary(
        self, agent, product, monkeypatch
    ):
        seen = []
        monkeypatch.setattr(agent, "ug_version", lambda: "1.2.3")
        monkeypatch.setattr(agent, "agent_version", lambda binary: seen.append(binary) or "4.5.6")

        overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, {"oss": ["system.ai.k"]})

        entry = overlay["provider"]["databricks-oss"]["models"]["system.ai.k"]
        assert entry["headers"]["User-Agent"] == _ua(product)
        assert seen == [product]

    @pytest.mark.parametrize("bucket", ["anthropic", "gemini", "oss"])
    def test_request_tags_ride_on_every_provider(self, agent, product, bucket, monkeypatch):
        monkeypatch.setenv("AI_GATEWAY_REQUEST_TAGS", f"  {TAGS}  ")

        overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, {bucket: ["system.ai.k"]})

        provider = next(iter(overlay["provider"].values()))
        assert provider["models"]["system.ai.k"]["headers"][TAGS_HEADER] == TAGS
        assert TAGS_HEADER not in provider["options"]["headers"]

    def test_request_tags_with_a_line_break_are_dropped(self, agent, product, monkeypatch):
        monkeypatch.setenv("AI_GATEWAY_REQUEST_TAGS", 'a\n{"x":"y"}')

        overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, {"oss": ["system.ai.k"]})

        headers = overlay["provider"]["databricks-oss"]["models"]["system.ai.k"]["headers"]
        assert TAGS_HEADER not in headers


@pytest.mark.parametrize(("agent", "product"), AGENTS)
class TestWorkspaceSelector:
    def test_selector_rides_on_provider_and_model_headers_of_every_provider(self, agent, product):
        activate(SHARED, WSID)
        urls = {name: url.replace(WS, SHARED) for name, url in BASE_URLS.items()}

        overlay, _ = agent.render_overlay("m", "tok", urls, ALL_MODELS)

        for provider in overlay["provider"].values():
            assert provider["options"]["headers"] == {"Authorization": "Bearer tok", **SELECTOR}
            for entry in provider["models"].values():
                assert {k: entry["headers"][k] for k in SELECTOR} == SELECTOR

    def test_selector_is_read_from_the_first_base_url(self, agent, product):
        activate(SHARED, WSID)
        urls = {"oss": f"{SHARED}/ai-gateway/mlflow/v1", "anthropic": BASE_URLS["anthropic"]}

        overlay, _ = agent.render_overlay("m", "tok", urls, {"oss": ["system.ai.k"]})

        headers = overlay["provider"]["databricks-oss"]["options"]["headers"]
        assert headers["X-Databricks-Org-Id"] == WSID

        overlay, _ = agent.render_overlay(
            "m", "tok", dict(reversed(urls.items())), {"oss": ["system.ai.k"]}
        )
        assert (
            "X-Databricks-Org-Id" not in overlay["provider"]["databricks-oss"]["options"]["headers"]
        )

    def test_no_selector_on_another_host_or_without_base_urls(self, agent, product):
        activate(SHARED, WSID)

        overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, {"oss": ["system.ai.k"]})
        other = overlay["provider"]["databricks-oss"]["options"]["headers"]
        overlay, _ = agent.render_overlay("m", "tok", {}, {})

        assert other == {"Authorization": "Bearer tok"}
        assert overlay == {"model": "m"}


@pytest.mark.parametrize(("agent", "product"), AGENTS)
class TestTokenLimits:
    def test_only_oss_models_get_limits_whatever_their_id(self, agent, product):
        models = {
            "anthropic": ["glm-in-anthropic"],
            "gemini": ["glm-in-gemini"],
            "oss": ["system.ai.glm-4-6-flash"],
        }

        overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, models)

        providers = overlay["provider"]
        assert "limit" not in providers["databricks-anthropic"]["models"]["glm-in-anthropic"]
        assert "limit" not in providers["databricks-google"]["models"]["glm-in-gemini"]
        oss = providers["databricks-oss"]["models"]["system.ai.glm-4-6-flash"]
        assert oss["limit"] == {"context": 200000, "output": 25000}

    def test_limits_come_from_the_wrappers_model_token_limits(self, agent, product):
        models = {"anthropic": ["a"], "gemini": ["g"], "oss": ["o1", "o2"]}
        table = {"o1": {"context": 10, "output": 5}}

        with patch.object(agent, "model_token_limits", side_effect=table.get) as lookup:
            overlay, _ = agent.render_overlay("m", "tok", BASE_URLS, models)

        assert [call.args for call in lookup.call_args_list] == [("o1",), ("o2",)]
        oss = overlay["provider"]["databricks-oss"]["models"]
        assert oss["o1"]["limit"] == {"context": 10, "output": 5}
        assert "limit" not in oss["o2"]

    def test_oss_model_overlay_adds_limit_only_when_known(self, agent, product):
        ua = {"User-Agent": "u"}

        assert agent._oss_model_overlay("system.ai.glm-5-2", ua) == {
            "headers": ua,
            "limit": {"context": 200000, "output": 25000},
        }
        assert agent._oss_model_overlay("system.ai.kimi-k2-7-code", ua) == {"headers": ua}
