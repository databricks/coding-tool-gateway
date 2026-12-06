"""Component coverage for Cowork's real hook, generator and routing transport."""

import json
import sys
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from ucode import cli, config_io, state
from ucode.agents.desktop import claude as desktop
from ucode.agents.desktop import cowork, cowork_routing

WORKSPACE = "https://workspace.example"
HAIKU = "system.ai.claude-haiku-4-5"
SONNET = "system.ai.claude-sonnet-4-6"
CUSTOM_CLAUDE = "main.models.claude-sonnet-4-6"
CUSTOM_CLAUDE_ALIAS = (
    "anthropic-aigw-109097105110.109111100101108115."
    "099108097117100101045115111110110101116045052045054"
)
GPT_CUSTOM_ALIAS = "anthropic-aigw-109097105110.109111100101108115.103112116045054045108117110097"


@pytest.fixture
def configured(monkeypatch, tmp_path):
    saved = {
        "workspace": WORKSPACE,
        "profile": "chosen",
        cowork_routing.ENABLED_STATE_KEY: True,
    }
    state.save_state(saved)
    directory = tmp_path / "native-profile/configLibrary"
    directory.mkdir(parents=True)
    monkeypatch.setattr(desktop, "claude_desktop_directory", lambda: directory)
    desktop.configure_claude_desktop(
        model_ids=[HAIKU, SONNET],
        base_url=WORKSPACE + "/ai-gateway/anthropic",
        helper_command=sys.executable,
        helper_args=["helper"],
    )
    config = cowork_routing.configuration(
        saved,
        {"inferenceModels": [{"name": HAIKU}, {"name": SONNET}]},
    )
    # Databricks authentication is external; the actual hook and router transport run below.
    monkeypatch.setattr(cowork_routing, "get_databricks_token", lambda *a: "test-token")
    return config


def spawn(**changes):
    payload = {
        "hook_event_name": "NativeRoute",
        "session_id": "session",
        "tool_use_id": "spawn-1",
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": "general-purpose",
            "description": "Read a file",
            "prompt": "Read report.txt and return its value.",
            "run_in_background": True,
            "model": "haiku",
        },
    }
    payload.update(changes)
    return payload


def transport(selected=SONNET, *, status=200, body=None):
    requests = []

    def open_request(request, **kwargs):
        requests.append((request, kwargs))
        if status != 200:
            import urllib.error

            raise urllib.error.HTTPError(request.full_url, status, "error", {}, None)
        response = (
            body
            if body is not None
            else {"route_selection": [{"route_option": {"model": selected, "harness": "claude"}}]}
        )
        response_obj = SimpleNamespace(status=200, read=lambda: json.dumps(response).encode())
        return _Response(response_obj)

    return open_request, requests


class _Response:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self.response

    def __exit__(self, *args):
        return False


@pytest.fixture
def cowork_cli(configured, tmp_path, monkeypatch):
    directory = tmp_path / "desktop/configLibrary"
    directory.mkdir(parents=True)
    monkeypatch.setattr(desktop, "claude_desktop_directory", lambda: directory)
    desktop.configure_claude_desktop(
        model_ids=[HAIKU, SONNET],
        base_url=WORKSPACE + "/ai-gateway/anthropic",
        helper_command="/absolute/python",
        helper_args=["helper"],
    )
    account = tmp_path / "desktop/local-agent-mode-sessions/account/org"
    account.mkdir(parents=True)
    monkeypatch.setattr(cowork, "_cowork_sessions_root_exists", lambda: True)
    monkeypatch.setattr(cowork, "discover_cowork_root", lambda: account)
    monkeypatch.setattr(cowork, "_install_plugin", lambda *args: None)
    monkeypatch.setattr(cli, "load_managed_mcp_servers", lambda *args: [])
    monkeypatch.setattr(cowork, "_workspace_skill_records", lambda *args: [])
    saved = state.load_state()
    saved[cowork_routing.ENABLED_STATE_KEY] = False
    state.save_state(saved)
    root = config_io.APP_DIR / cowork.MARKETPLACE_DIRECTORY_NAME / "plugins/ug"
    return (
        CliRunner(),
        root,
        next(path for path in directory.glob("*.json") if path.stem != "_meta"),
    )


def test_hook_cli_outputs_only_json_on_invalid_input(tmp_path):
    result = CliRunner().invoke(
        cli.app,
        ["cowork-router-hook", "--host", WORKSPACE, "--config", str(tmp_path / "missing")],
        input="{}",
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {}
