"""Exercise the generated Cowork display module in the real native extension host."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from session import Session, install_header_mod

from tests.native_claude.messages_api import messages_api
from ucode.agents.claude import _enable_header_mod
from ucode.agents.desktop import claude as desktop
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


@pytest.mark.parametrize(
    ("selector", "show_model"),
    [(None, False), ("subagent_orch_v0", True)],
    ids=["blind", "visible"],
)
@pytest.mark.parametrize("fallback", [False, True], ids=["stream", "fallback"])
def test_native_cowork_toggles_attribute_messages_requests(
    native_binary, tmp_path, monkeypatch, selector, show_model, fallback
):
    """Exercise configured presets and native off/on controls through real routed spawns.

    The upstream model is controlled; this is protocol coverage, not Desktop UI
    or live gateway inference. The managed mod runs in an isolated policy directory.
    An inherited CLI routing flag must not override Cowork controls.
    """
    for name in (
        "SMART_ROUTER_CONFIG_VERSION",
        "ROUTER_POLICIES_VERSION",
        "ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI",
    ):
        monkeypatch.delenv(name, raising=False)
    if selector is not None:
        monkeypatch.setenv("SMART_ROUTER_CONFIG_VERSION", selector)
    monkeypatch.setenv("SMART_ROUTER_NAME", "task_v3")
    selected = "claude-haiku-4-5"
    parent = "claude-sonnet-4-6"
    usage = {"input_tokens": 10, "output_tokens": 2}

    def reply(text):
        return {"content": [{"type": "text", "text": text}], "usage": usage}

    replies = []
    routing_requests = []

    def choose_route(request):
        routing_requests.append(request)
        return {
            "route_selection": [{"route_option": {"model": selected, "harness": "claude"}}],
            "rationale": "Small delegated assignment.",
        }

    with messages_api(replies, route=choose_route) as (base, requests):
        root = tmp_path / "session"
        plugin = tmp_path / "cowork"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin/plugin.json").write_text(
            json.dumps({"name": "ug", "version": "1.0.0"})
        )
        saved = {"workspace": base, "profile": "fixture", cowork_routing.ENABLED_STATE_KEY: True}
        profile = desktop.render_profile(
            model_ids=[selected, parent],
            base_url=base + "/ai-gateway/anthropic",
            helper_command="/runtime/python",
            helper_args=["headers"],
        )
        config = cowork_routing.configuration(saved, profile)
        cowork_routing.write_plugin(plugin, config, None)
        assert (
            json.loads((plugin / cowork_routing.CONFIG_FILENAME).read_text())["show_model"]
            is show_model
        )
        app = root / ".ucode"
        app.mkdir(parents=True)
        (app / "state.json").write_text(
            json.dumps({"state_version": 3, "workspaces": {base: saved}})
        )
        directory = desktop.claude_desktop_directory(home=root)
        assert directory is not None
        directory.mkdir(parents=True)
        (directory / f"{desktop.PROFILE_ID}.json").write_text(json.dumps(profile))
        (directory / desktop.META_FILENAME).write_text(
            json.dumps({"appliedId": desktop.PROFILE_ID})
        )
        policy = {}
        _enable_header_mod(policy, install_header_mod(tmp_path / "managed-mod"))
        env = {
            "PYTHONPATH": str(Path(__file__).parents[2] / "src"),
            "DATABRICKS_BEARER": "fixture-token",
            "ENABLE_SMART_ROUTING_V2": "1",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": parent,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1" if fallback else "",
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
            expected_recipes = []
            for phase, (action, recipe) in enumerate(
                [(None, "task_v3"), ("off", "DISABLED"), ("on", "task_v3")]
            ):
                if action:
                    result = session.send(f"/smart-router {action}")
                    assert f"Smart Router is {action}" in result["result"], (
                        result,
                        "".join(session.errors),
                    )
                    assert result["num_turns"] == 0
                    logs = session.send("/smart-router logs")
                    assert logs["num_turns"] == 0
                    assert selected in logs["result"]
                assignment = {
                    "description": "Read the child assignment",
                    "prompt": "Reply with child done.",
                    "subagent_type": "general-purpose",
                    "model": "haiku",
                    "run_in_background": False,
                }
                replies.extend(
                    [
                        {
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": f"toolu_phase_{phase}",
                                    "name": "Agent",
                                    "input": assignment,
                                }
                            ],
                            "usage": usage,
                        },
                        reply("child done"),
                        reply("parent done"),
                    ]
                )
                before = len(routing_requests)
                result = session.send("Delegate to the child, then say parent done.")
                assert result["result"] == "parent done", result
                routed = action != "off"
                assert [request["model"] for request in requests[-3:]] == [
                    parent,
                    selected if routed else parent,
                    parent,
                ]
                decisions = routing_requests[before:]
                assert bool(decisions) is routed
                for decision in decisions:
                    route_selector = decision["route_selector"]
                    assert route_selector["router_name"] == "task_v3"
                    if selector is None:
                        assert route_selector["config"]["smart_router"]["policy_version"] == (
                            "router-policies-v1"
                        )
                    else:
                        assert "config" not in route_selector
                assert [request.get("smart_router_recipe_name") for request in requests[-3:]] == [
                    recipe,
                    recipe,
                    recipe,
                ]
                expected_recipes.extend([recipe, recipe, recipe])
                records = [
                    json.loads(line)
                    for path in (app / "smart-router/sessions").glob("cowork-*.jsonl")
                    for line in path.read_text().splitlines()
                    if json.loads(line).get("type") == "decision"
                ]
                assert len(records) == (2 if phase == 2 else 1)
                assert records[-1]["selected_model"] == selected
                assert records[-1]["tool_use_id"] == f"toolu_phase_{2 if phase == 2 else 0}"
                count = len(requests)
                for command in (
                    "/smart-router logs",
                    f"/smart-router logs --id {records[-1]['decision_id'][:8]}",
                ):
                    logs = session.send(command)
                    assert logs["num_turns"] == 0
                    assert records[-1]["decision_id"][:8] in logs["result"]
                    assert selected in logs["result"]
                    assert "Reply with child done" in logs["result"]
                assert len(requests) == count

        assert len(requests) == len(replies)
        assert len(routing_requests) == 2
        assert all(
            request["task"]["prompt"] == "Reply with child done." for request in routing_requests
        )
        assert [request.get("smart_router_recipe_name") for request in requests] == expected_recipes
        assert all(request["caller_field"] == "keep" for request in requests)
