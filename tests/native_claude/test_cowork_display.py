"""Exercise the generated Cowork display module in the real native extension host."""

import json
import shutil
import subprocess
from pathlib import Path

from session import Session, install_header_mod

from tests.native_claude.messages_api import messages_api
from ucode.agents.claude import _enable_header_mod
from ucode.agents.desktop import cowork_routing


def test_native_cowork_stream_display(native_binary, tmp_path):
    """Preserve native permission checks while displaying independent routing decisions."""
    plugin = tmp_path / "plugin"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "ug", "version": "1.0.0", "description": "Cowork routing display"})
    )
    cowork_routing.write_plugin(
        plugin,
        {"workspace": "https://workspace.example", "models": ["system.ai.claude-haiku-5-5"]},
        None,
    )
    shutil.copytree(Path(__file__).with_name("cowork_display_tests"), plugin / "tests")
    for command in ("validate", "test"):
        result = subprocess.run(
            [native_binary, "plugin", command, str(plugin)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "(fail)" not in result.stdout + result.stderr, result.stdout + result.stderr


def test_native_cowork_toggles_attribute_messages_requests(native_binary, tmp_path):
    """Inspect actual native parent HTTP bodies across local off/on commands.

    The upstream model is controlled; this is protocol coverage, not Desktop UI
    or live gateway inference. The managed mod runs in an isolated policy directory.
    """
    selected = "claude-haiku-4-5"
    usage = {"input_tokens": 10, "output_tokens": 2}

    def reply(text):
        return {"content": [{"type": "text", "text": text}], "usage": usage}

    replies = [reply("on"), reply("off"), reply("back-on")]
    with messages_api(replies) as (base, requests):
        root = tmp_path / "session"
        plugin = tmp_path / "cowork"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin/plugin.json").write_text(
            json.dumps({"name": "ug", "version": "1.0.0"})
        )
        config = {
            "version": 1,
            "workspace": base,
            "profile": "fixture",
            "use_pat": False,
            "models": [selected, "claude-sonnet-4-6"],
            "headers": {},
            "router_name": "task_v3",
        }
        cowork_routing.write_plugin(plugin, config, None)
        app = root / ".ucode"
        app.mkdir(parents=True)
        (app / "state.json").write_text(
            json.dumps(
                {"state_version": 3, "workspaces": {base: {cowork_routing.ENABLED_STATE_KEY: True}}}
            )
        )
        policy = {}
        _enable_header_mod(policy, install_header_mod(tmp_path / "managed-mod"))
        env = {
            "PYTHONPATH": str(Path(__file__).parents[2] / "src"),
            "DATABRICKS_BEARER": "fixture-token",
        }
        with Session(
            native_binary,
            root,
            env,
            api=base,
            plugin_root=plugin,
            managed_settings=policy,
            user_settings={"permissions": {"allow": ["Agent"]}},
        ) as session:
            for action in (None, "off", "on"):
                if action:
                    result = session.send(f"/smart-router {action}")
                    assert f"Smart Router is {action}" in result["result"], (
                        result,
                        "".join(session.errors),
                    )
                    assert result["num_turns"] == 0
                    logs = session.send("/smart-router logs")
                    assert logs["num_turns"] == 0
                    assert "No routed subagents" in logs["result"]
                session.send("Reply with the current phase.")
        assert len(requests) == len(replies)
        assert [request.get("smart_router_recipe_name") for request in requests] == [
            "task_v3",
            "DISABLED",
            "task_v3",
        ]
        assert all(request["caller_field"] == "keep" for request in requests)
        assert requests[0]["model"] == requests[2]["model"] == "claude-sonnet-4-6"
