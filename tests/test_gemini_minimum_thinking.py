"""Coverage for minimum-thinking settings in Gemini launch tests."""

import json

import pytest

from tests.test_e2e import _set_gemini_minimum_thinking


@pytest.mark.parametrize(
    ("model", "level"),
    [
        ("system.ai.gemini-4-carbon", "LOW"),
        ("system.ai.gemini-4-argon", "LOW"),
        ("system.ai.gemini-4-neon", "LOW"),
        ("system.ai.gemini-4-hydrogen", "LOW"),
        ("system.ai.gemini-3-8-flash", "LOW"),
        ("system.ai.gemini-3-7-flash", "LOW"),
        ("system.ai.gemini-3-6-flash", "MINIMAL"),
        ("system.ai.gemini-3-5-flash", "MINIMAL"),
        ("system.ai.gemini-3-1-flash-lite", "MINIMAL"),
    ],
)
def test_minimum_thinking_is_model_scoped_and_preserves_existing_settings(tmp_path, model, level):
    path = tmp_path / "settings.json"
    settings = {
        "security": {"auth": {"selectedType": "gemini-api-key"}},
        "modelConfigs": {"customOverrides": [{"match": {"model": "other"}, "modelConfig": {}}]},
    }
    path.write_text(json.dumps(settings), encoding="utf-8")

    _set_gemini_minimum_thinking(path, model)

    actual = json.loads(path.read_text(encoding="utf-8"))
    assert actual["security"] == settings["security"]
    assert actual["modelConfigs"]["customOverrides"] == [
        *settings["modelConfigs"]["customOverrides"],
        {
            "match": {"model": model},
            "modelConfig": {"generateContentConfig": {"thinkingConfig": {"thinkingLevel": level}}},
        },
    ]


@pytest.mark.parametrize("model", ["system.ai.future-gemini", "custom.schema.gemini-4-carbon"])
def test_unknown_model_keeps_its_original_settings(tmp_path, model):
    path = tmp_path / "settings.json"
    original = '{"security":{"auth":{"selectedType":"gemini-api-key"}}}'
    path.write_text(original, encoding="utf-8")

    _set_gemini_minimum_thinking(path, model)

    assert path.read_text(encoding="utf-8") == original
