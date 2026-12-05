"""Lowest-thinking caps applied to agent launch-test configs.

OpenCode hardcodes long thinking for reasoning models: ``thinkingLevel: "high"`` for
gemini-3+ on @ai-sdk/google and ``reasoningEffort: "medium"`` for gpt-5 ids. That pushed
gemini-4-argon past the launch timeout (PR #2137). The launch tests instead apply the
lowest level each provider's wire format supports to every managed model before running
the agent, mirroring the Gemini CLI's LOW/MINIMAL defaults (PR #2133).
"""

from __future__ import annotations

import json
from pathlib import Path

# The gateway accepts MINIMAL for these models and rejects it for 3.6 Flash (PR #2133),
# so both the Gemini CLI and OpenCode caps share the set.
GEMINI_MINIMAL_MODELS = frozenset({"system.ai.gemini-3-5-flash", "system.ai.gemini-3-1-flash-lite"})


def configure_gemini_test_thinking(settings_path: Path) -> None:
    """Append LOW/MINIMAL thinking overrides to the Gemini CLI's test settings."""
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    overrides = settings.setdefault("modelConfigs", {}).setdefault("customOverrides", [])
    for match, level in (
        ({"overrideScope": "core"}, "LOW"),
        *(({"model": model}, "MINIMAL") for model in sorted(GEMINI_MINIMAL_MODELS, reverse=True)),
    ):
        overrides.append(
            {
                "match": match,
                "modelConfig": {
                    "generateContentConfig": {"thinkingConfig": {"thinkingLevel": level}}
                },
            }
        )
    settings_path.write_text(json.dumps(settings), encoding="utf-8")


def configure_opencode_thinking(config_path: Path) -> None:
    """Set the lowest thinking level for every managed OpenCode model in its config.

    Gemini gets ``thinkingLevel`` (MINIMAL only where the gateway accepts it). The
    ``databricks-anthropic`` and ``databricks-oss`` providers (the Anthropic Messages
    provider for Claude, and the OpenAI-compatible Responses provider for GPT and
    open-weight models) get no thinking field: captured default requests show OpenCode
    sends no thinking there, which is already the lowest level, and some Claude models
    reject budget thinking outright — so OpenCode's defaults stay in place.
    """
    config = json.loads(config_path.read_text(encoding="utf-8"))
    providers = config.get("provider", {})
    for model_id, entry in providers.get("databricks-google", {}).get("models", {}).items():
        if model_id.lower().endswith("-image"):
            continue
        thinking = entry.setdefault("options", {}).setdefault("thinkingConfig", {})
        thinking["thinkingLevel"] = "minimal" if model_id in GEMINI_MINIMAL_MODELS else "low"
    config_path.write_text(json.dumps(config), encoding="utf-8")
