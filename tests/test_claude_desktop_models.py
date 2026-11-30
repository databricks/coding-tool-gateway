"""Names accepted by Claude Desktop 5.11492.5's gateway validator."""

import pytest

from ucode.agents.desktop.claude_models import compatible_model_id


@pytest.mark.parametrize(
    "model",
    [
        "main.models.claude_haiku",
        "main.models.ANTHROPIC_ROUTE",
        "main.models.sonnet",
        "OPUS-4.8",
        "fable",
        "mythos",
        "claude-linguist",
        "claude-unicorn",
        "anthropic-aigw-deadbeef-main.models.custom",
    ],
)
def test_anthropic_markers_need_no_claude_hyphen(model):
    assert compatible_model_id(model) == model


@pytest.mark.parametrize(
    "model",
    [
        "claude-gpt",
        "anthropic-glm",
        "claude-kimi",
        "claude-gemini",
        "sonnet-CODEX",
        "claude-phi3",
        "claude.ling.route",
        "claude.unic.route",
        "claude.amazon.nova",
        "claude-k2.route",
        "claude-m2.route",
        "claude-ds-route",
        "gpt_catalog.models.claude-haiku",
        "main.gemini_schema.anthropic-route",
        "anthropic-aigw-2b40afe0-system.ai.gpt-5-6-luna",
        "main.models.custom_39887",
    ],
)
def test_rejected_names_take_precedence_over_anthropic_markers(model):
    assert compatible_model_id(model) is None


def test_custom_service_uses_existing_gateway_alias_format():
    assert compatible_model_id("main.models.custom") == (
        "anthropic-aigw-42886d28-main.models.custom"
    )
