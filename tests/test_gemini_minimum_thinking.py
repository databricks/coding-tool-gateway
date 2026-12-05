"""Coverage for thinking settings in Gemini launch tests."""

import json

from tests.test_e2e import _configure_gemini_test_thinking


def test_launch_thinking_defaults_to_low_with_older_model_overrides(tmp_path):
    path = tmp_path / "settings.json"
    settings = {
        "security": {"auth": {"selectedType": "gemini-api-key"}},
        "modelConfigs": {"customOverrides": [{"match": {"model": "other"}, "modelConfig": {}}]},
    }
    path.write_text(json.dumps(settings), encoding="utf-8")

    _configure_gemini_test_thinking(path)

    actual = json.loads(path.read_text(encoding="utf-8"))
    assert actual["security"] == settings["security"]
    assert actual["modelConfigs"]["customOverrides"] == [
        *settings["modelConfigs"]["customOverrides"],
        {
            "match": {"overrideScope": "core"},
            "modelConfig": {"generateContentConfig": {"thinkingConfig": {"thinkingLevel": "LOW"}}},
        },
        {
            "match": {"model": "system.ai.gemini-3-5-flash"},
            "modelConfig": {
                "generateContentConfig": {"thinkingConfig": {"thinkingLevel": "MINIMAL"}}
            },
        },
        {
            "match": {"model": "system.ai.gemini-3-1-flash-lite"},
            "modelConfig": {
                "generateContentConfig": {"thinkingConfig": {"thinkingLevel": "MINIMAL"}}
            },
        },
    ]


def test_unknown_model_uses_low_default(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{}", encoding="utf-8")
    _configure_gemini_test_thinking(path)

    overrides = json.loads(path.read_text(encoding="utf-8"))["modelConfigs"]["customOverrides"]
    default = next(rule for rule in overrides if rule["match"] == {"overrideScope": "core"})
    assert (
        default["modelConfig"]["generateContentConfig"]["thinkingConfig"]["thinkingLevel"] == "LOW"
    )
    assert not any(
        rule["match"].get("model") == "custom.schema.future-gemini" for rule in overrides
    )


def test_launch_thinking_creates_model_config_when_absent(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"security":{"auth":{"selectedType":"gemini-api-key"}}}', encoding="utf-8")

    _configure_gemini_test_thinking(path)

    actual = json.loads(path.read_text(encoding="utf-8"))
    assert actual["security"]["auth"]["selectedType"] == "gemini-api-key"
    assert len(actual["modelConfigs"]["customOverrides"]) == 3
