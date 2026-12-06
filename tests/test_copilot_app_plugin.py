import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ucode.agents.desktop import copilot_app_plugin as plugin

NODE = shutil.which("node")
PLUGIN_SOURCE = Path(plugin.__file__).parent


def _config(**overrides) -> plugin.PluginConfig:
    values = {
        "workspace": "https://example.cloud.databricks.com",
        "ug_path": "/opt/ug/bin/ug",
        "profile": "dev",
        "headers": {
            "User-Agent": "ucode/1.0 copilot/1.4.2",
            "x-databricks-use-coding-agent-mode": "true",
        },
        "path_dirs": ("/opt/ug/bin",),
        "providers": (
            plugin.PluginProvider(
                id="11111111-1111-5111-8111-111111111111",
                wire="anthropic",
                base_path="/ai-gateway/anthropic",
                models=(
                    plugin.PluginModel(
                        "claude-sonnet-5", "system.ai.claude-sonnet-5", "Claude Sonnet 5"
                    ),
                ),
            ),
            plugin.PluginProvider(
                id="22222222-2222-5222-8222-222222222222",
                wire="responses",
                base_path="/ai-gateway/mlflow/v1",
                models=(plugin.PluginModel("gpt-6", "system.ai.gpt-6", "GPT-6"),),
            ),
            plugin.PluginProvider(
                id="33333333-3333-5333-8333-333333333333",
                wire="completions",
                base_path="/ai-gateway/mlflow/v1",
                models=(plugin.PluginModel("glm-5", "system.ai.glm-5", "GLM 5"),),
            ),
        ),
    }
    values.update(overrides)
    return plugin.PluginConfig(**values)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(plugin.time, "sleep", lambda seconds: None)
    return tmp_path


def _settings(home: Path) -> Path:
    return home / ".copilot" / "settings.json"


class TestExtensionConfig:
    def test_providers_keep_ids_wires_and_headers(self):
        config = plugin.extension_config(_config())
        claude, gpt, open_models = config["providers"]
        assert claude == {
            "name": "11111111-1111-5111-8111-111111111111",
            "type": "anthropic",
            "baseUrl": "https://example.cloud.databricks.com/ai-gateway/anthropic",
            "headers": {
                "User-Agent": "ucode/1.0 copilot/1.4.2",
                "x-databricks-use-coding-agent-mode": "true",
            },
        }
        assert (gpt["type"], gpt["wireApi"], gpt["baseUrl"]) == (
            "openai",
            "responses",
            "https://example.cloud.databricks.com/ai-gateway/mlflow/v1",
        )
        assert (open_models["type"], open_models["wireApi"]) == ("openai", "completions")

    def test_models_match_the_picker_rows(self):
        models = plugin.extension_config(_config())["models"]
        assert models[0] == {
            "id": "claude-sonnet-5",
            "modelId": "claude-sonnet-5",
            "provider": "11111111-1111-5111-8111-111111111111",
            "wireModel": "system.ai.claude-sonnet-5",
            "name": "Claude Sonnet 5",
        }
        assert [m["provider"][0] for m in models] == ["1", "2", "3"]

    def test_models_repeat_the_rows_limits_and_vision(self):
        model = plugin.PluginModel(
            "claude-sonnet-5",
            "system.ai.claude-sonnet-5",
            "Claude Sonnet 5",
            (936_000, 64_000),
            True,
        )
        provider = plugin.PluginProvider("p", "anthropic", "/ai-gateway/anthropic", (model,))
        (entry,) = plugin.extension_config(_config(providers=(provider,)))["models"]
        assert entry["maxPromptTokens"] == 936_000
        assert entry["maxOutputTokens"] == 64_000
        assert entry["maxContextWindowTokens"] == 1_000_000
        assert entry["capabilities"] == {"supports": {"vision": True}}

    def test_a_small_output_limit_is_left_to_the_runtime(self):
        model = plugin.PluginModel("m", "system.ai.m", "M", (100_000, 16_000))
        provider = plugin.PluginProvider("p", "completions", "/ai-gateway/mlflow/v1", (model,))
        (entry,) = plugin.extension_config(_config(providers=(provider,)))["models"]
        assert entry["maxPromptTokens"] == 100_000
        assert "maxOutputTokens" not in entry
        assert "maxContextWindowTokens" not in entry

    def test_reasoning_effort_can_be_turned_off(self):
        model = plugin.PluginModel("glm-5", "system.ai.glm-5", "GLM 5", reasoning_effort=False)
        provider = plugin.PluginProvider("p", "completions", "/ai-gateway/mlflow/v1", (model,))
        (entry,) = plugin.extension_config(_config(providers=(provider,)))["models"]
        assert entry["capabilities"] == {"supports": {"reasoningEffort": False}}
        assert "capabilities" not in plugin.extension_config(_config())["models"][1]

    def test_app_rows_and_databricks_path(self):
        rows = plugin.AppProviderRows(
            provider={"id": "p", "name": "Databricks GPT", "kind": "custom", "settings": {}},
            secret=None,
            models=({"id": "m", "providerId": "p", "modelId": "gpt-6"},),
        )
        config = plugin.extension_config(
            _config(
                app_providers=(rows,),
                owned_provider_ids=("p", "q"),
                databricks_path="/usr/local/bin/databricks",
            )
        )
        assert config["app"] == {
            "providers": [
                {
                    "provider": {
                        "id": "p",
                        "name": "Databricks GPT",
                        "kind": "custom",
                        "settings": {},
                    },
                    "secret": None,
                    "models": [{"id": "m", "providerId": "p", "modelId": "gpt-6"}],
                }
            ],
            "ownedProviderIds": ["p", "q"],
        }
        assert config["databricksPath"] == "/usr/local/bin/databricks"
        assert plugin.extension_config(_config())["app"] == {
            "providers": [],
            "ownedProviderIds": [],
        }

    def test_the_seat_relay_is_off_unless_it_names_a_provider_service(self):
        assert plugin.extension_config(_config())["seatRelay"] is None
        config = plugin.extension_config(
            _config(
                headers={"X-Team": "data"},
                seat_relay="main.default.copilot_seats",
                user_agent="ucode/1.0 (linux ubuntu-24.04; x86_64)",
            )
        )
        assert config["seatRelay"] == {
            "gatewayBase": "https://example.cloud.databricks.com",
            "providerService": "main.default.copilot_seats",
            "headers": {"X-Team": "data"},
            "userAgent": "ucode/1.0 (linux ubuntu-24.04; x86_64)",
            "askGitHub": True,
        }

    def test_a_pat_token_command_and_hint(self):
        config = plugin.extension_config(_config(use_pat=True))
        assert config["tokenCommand"][-1] == "--use-pat"
        assert config["tokenCommand"][0] == "/opt/ug/bin/ug"
        assert config["ugPath"] == "/opt/ug/bin/ug"
        assert "`token = <PAT>` entry under [dev]" in config["loginHint"]

    def test_a_custom_oauth_token_command_and_hint(self):
        oauth = {
            "client_id": "my-app",
            "redirect_url": "http://localhost:8020",
            "scopes": ["all-apis", "offline_access"],
        }
        config = plugin.extension_config(_config(profile=None, custom_oauth=oauth))
        assert config["tokenCommand"] == [
            "/opt/ug/bin/ug",
            "auth-token",
            "--host",
            "https://example.cloud.databricks.com",
            "--client-id",
            "my-app",
            "--redirect-url",
            "http://localhost:8020",
            "--scopes",
            "all-apis,offline_access",
        ]
        assert "Rerun `ug configure`" in config["loginHint"]
        with_profile = plugin.extension_config(
            _config(profile=None, custom_oauth={**oauth, "profile": "ug-oauth"})
        )
        assert with_profile["tokenCommand"][-2:] == ["--profile", "ug-oauth"]

    def test_a_missing_ug_hint_names_its_path(self):
        assert "/opt/ug/bin/ug" in plugin.extension_config(_config())["missingUgHint"]

    def test_token_command_and_hint_name_the_workspace_and_profile(self):
        config = plugin.extension_config(_config())
        assert config["tokenCommand"] == [
            "/opt/ug/bin/ug",
            "auth-token",
            "--host",
            "https://example.cloud.databricks.com",
            "--profile",
            "dev",
        ]
        assert (
            "databricks auth login --host https://example.cloud.databricks.com --profile dev"
            in (config["loginHint"])
        )
        assert config["pathDirs"] == ["/opt/ug/bin"]

    def test_without_profile(self):
        config = plugin.extension_config(_config(profile=None))
        assert "--profile" not in config["tokenCommand"]
        assert "--profile" not in config["loginHint"]

    def test_trailing_slash_on_workspace(self):
        config = plugin.extension_config(_config(workspace="https://example.cloud.databricks.com/"))
        assert (
            config["providers"][0]["baseUrl"]
            == "https://example.cloud.databricks.com/ai-gateway/anthropic"
        )


def _extension_config(root: Path) -> dict:
    return json.loads(
        (
            root / "plugins" / "unity-gateway" / "extensions" / "databricks" / "config.json"
        ).read_text()
    )


@pytest.mark.skipif(NODE is None, reason="node is not installed")
class TestExtensionSource:
    @pytest.mark.parametrize(
        "name",
        [
            "extension.mjs",
            "ug-plugin.mjs",
            "app-rows.mjs",
            "app-remove.mjs",
            "app-restart.mjs",
            "app-state.mjs",
            "app-host.mjs",
            "app-proxy.mjs",
            "app-windows.mjs",
            "app-debug.mjs",
            "app-system-proxy.mjs",
            "app-seat-relay.mjs",
            "app-seat-redirect.mjs",
        ],
    )
    def test_syntax(self, name):
        subprocess.run([NODE, "--check", str(PLUGIN_SOURCE / name)], check=True)
