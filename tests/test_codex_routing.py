"""Tests for Codex smart-routing hooks."""

from __future__ import annotations

import json

from ucode.smart_routing import codex_routing
from ucode.smart_routing.codex_hooks import routing_models

WS = "https://example.databricks.com"


def test_routing_models_combines_and_deduplicates_codex_and_oss_models():
    assert routing_models(
        {
            "codex_models": ["system.ai.gpt-5-6-sol", "system.ai.gpt-oss-120b"],
            "oss_models": ["system.ai.gpt-oss-120b", "system.ai.glm-5-2"],
        }
    ) == [
        "system.ai.gpt-5-6-sol",
        "system.ai.gpt-oss-120b",
        "system.ai.glm-5-2",
    ]


class _Response:
    def __init__(self, payload: dict):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def test_codex_model_id_maps_uc_gpt_models_to_codex_slugs():
    expected = {
        "system.ai.gpt-5-2": "gpt-5.2",
        "system.ai.gpt-5-4": "gpt-5.4",
        "system.ai.gpt-5-4-mini": "gpt-5.4-mini",
        "system.ai.gpt-5-5": "gpt-5.5",
        "system.ai.gpt-5-6-luna": "gpt-5.6-luna",
        "system.ai.gpt-5-6-sol": "gpt-5.6-sol",
        "system.ai.gpt-5-6-terra": "gpt-5.6-terra",
    }
    assert {model: codex_routing.codex_model_id(model) for model in expected} == expected
    assert codex_routing.codex_model_id("system.ai.gpt-5-6-experimental") == "gpt-5.6-experimental"
    assert codex_routing.codex_model_id("system.ai.glm-5-2") == "system.ai.glm-5-2"


def test_non_spawn_tool_has_no_opinion():
    assert (
        codex_routing.route_pre_tool_use(
            {"tool_name": "Bash", "tool_input": {"command": "true"}},
            workspace=WS,
            token="token",
            available_models=["databricks-gpt-5"],
        )
        is None
    )
