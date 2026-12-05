"""Lowest-thinking caps applied to agent launch-test configs.

OpenCode hardcodes long thinking for reasoning models: ``thinkingLevel: "high"`` for
gemini-3+ on @ai-sdk/google and ``reasoningEffort: "medium"`` for gpt-5 ids. That pushed
gemini-4-argon past the launch timeout (PR #2137). The launch tests instead apply the
lowest level each provider's wire format supports to every managed model before running
the agent, mirroring the Gemini CLI's LOW/MINIMAL defaults (PR #2133).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# The gateway accepts MINIMAL for these models and rejects it for 3.6 Flash (PR #2133),
# so both the Gemini CLI and OpenCode caps share the set.
GEMINI_MINIMAL_MODELS = frozenset({"system.ai.gemini-3-5-flash", "system.ai.gemini-3-1-flash-lite"})
# OSS models that are reasoning-capable: the gpt-5/6, o3/o4 and codex families OpenCode
# itself already sends reasoning effort to. Other OSS models get no reasoning field,
# matching OpenCode's default, because they reject the field.
OSS_REASONING_PATTERN = re.compile(r"(gpt-[56]|o[34]|codex)", re.IGNORECASE)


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

    Gemini gets ``thinkingLevel`` (MINIMAL only where the gateway accepts it), Claude
    gets Anthropic's minimum thinking budget, and reasoning-capable OSS models get
    ``reasoningEffort: minimal``. Image-only Gemini endpoints and non-reasoning OSS
    models reject these fields, so they are skipped.
    """
    config = json.loads(config_path.read_text(encoding="utf-8"))
    providers = config.get("provider", {})
    for model_id, entry in providers.get("databricks-google", {}).get("models", {}).items():
        if model_id.lower().endswith("-image"):
            continue
        thinking = entry.setdefault("options", {}).setdefault("thinkingConfig", {})
        thinking["thinkingLevel"] = "minimal" if model_id in GEMINI_MINIMAL_MODELS else "low"
    for entry in providers.get("databricks-anthropic", {}).get("models", {}).values():
        thinking = entry.setdefault("options", {}).setdefault("thinking", {})
        thinking.update({"type": "enabled", "budgetTokens": 1024})
    for model_id, entry in providers.get("databricks-oss", {}).get("models", {}).items():
        if not OSS_REASONING_PATTERN.search(model_id):
            continue
        entry.setdefault("options", {})["reasoningEffort"] = "minimal"
    config_path.write_text(json.dumps(config), encoding="utf-8")
