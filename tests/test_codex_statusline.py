"""Offline protocol and session isolation checks for the experimental Codex footer."""

import io
import json
import os
import queue
import subprocess
import sys
import threading

from ucode.constants import (
    ENABLE_SMART_ROUTING_ENV_VAR,
    ENABLE_SUBAGENT_ROUTING_ENV_VAR,
)
from ucode.smart_routing import codex_statusline as statusline
from ucode.smart_routing.session_env import (
    SESSION_ENV_VAR,
    start_session,
)


def _labels(tree):
    if isinstance(tree, str):
        return tree
    return " ".join(" ".join(_labels(child) for child in tree.get("children", [])).split())


def _read_lines(stream, replies):
    for line in stream:
        replies.put(line)


def test_launch_config_pins_session_without_credentials(tmp_path):
    controls = tmp_path / "controls with spaces.json"
    config = statusline.launch_config(controls)
    server = config["mcp_servers"][statusline.SERVER_NAME]
    assert server["command"] == sys.executable
    assert server["args"] == ["-P", "-X", "utf8", "-m", "ucode.smart_routing.codex_statusline"]
    assert server["env"] == {SESSION_ENV_VAR: str(controls)}
    assert config["features.tui_extensions_statusline"] is True
    assert config["tui.status_line_provider"] == {
        "server": statusline.SERVER_NAME,
        "tool": statusline.TOOL_NAME,
    }


def test_terminal_config_preserves_features_without_server_settings(tmp_path):
    config = statusline.launch_config(tmp_path / "controls.json")
    config["features"] = {
        "existing_feature": True,
        "multi_agent_v2": {"subagent_usage_hint_text": "child hint"},
    }
    config["features.hooks"] = True
    config["features.multi_agent_v2.non_code_mode_only"] = False
    config["features.multi_agent_v2.root_agent_usage_hint_text"] = "root hint"
    config["server_only"] = "private"
    assert statusline.tui_config(config) == {
        "features.tui_extensions_statusline": True,
        "features": {
            "existing_feature": True,
            "multi_agent_v2": {"subagent_usage_hint_text": "child hint"},
        },
        "features.hooks": True,
        "features.multi_agent_v2.non_code_mode_only": False,
        "features.multi_agent_v2.root_agent_usage_hint_text": "root hint",
        "tui.status_line_provider": {
            "server": statusline.SERVER_NAME,
            "tool": statusline.TOOL_NAME,
        },
    }
    assert statusline.tui_config({}) == {}


def test_statusline_tool_is_visible_to_the_app_only():
    (tool,) = statusline.respond("tools/list", {})["tools"]
    assert tool["_meta"]["ui"]["visibility"] == ["app"]
    assert tool["_meta"]["openai/ui"]["entrypoints"] == [
        {"type": "statusline", "resourceUri": statusline.RESOURCE_URI}
    ]


UNSUPPORTED = {"routing_disabled": True, "validation_ms": 120}
FAILED = {"routing_disabled": True, "validation_failed": True, "validation_ms": 90}


def _controls(tmp_path, monkeypatch, enabled):
    controls = tmp_path / "controls.json"
    controls.write_text(
        json.dumps(
            {
                ENABLE_SMART_ROUTING_ENV_VAR: "0",
                ENABLE_SUBAGENT_ROUTING_ENV_VAR: "1" if enabled else "0",
            }
        )
    )
    monkeypatch.setenv(SESSION_ENV_VAR, str(controls))
    return controls


def test_stdio_errors_leave_provider_available():
    requests = [
        "not-json",
        "[]",
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "unknown"}),
        json.dumps(
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "other"}}
        ),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
    ]
    output = io.StringIO()
    statusline.serve(io.StringIO("\n".join(requests) + "\n"), output)
    replies = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [reply["error"]["code"] for reply in replies[:-1]] == [-32700, -32600, -32601, -32602]
    assert replies[-1]["result"]["tools"][0]["_meta"]["openai/ui"]["entrypoints"] == [
        {"type": "statusline", "resourceUri": statusline.RESOURCE_URI}
    ]


def test_real_stdio_process_keeps_sessions_separate_and_polls_live_controls():
    processes = []
    try:
        for enabled in (True, False):
            env = os.environ.copy()
            controls = start_session(env)
            if not enabled:
                controls.write_text(
                    json.dumps(
                        {ENABLE_SMART_ROUTING_ENV_VAR: "0", ENABLE_SUBAGENT_ROUTING_ENV_VAR: "0"}
                    )
                )
            server = statusline.launch_config(controls)["mcp_servers"][statusline.SERVER_NAME]
            process = subprocess.Popen(
                [server["command"], *server["args"]],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            replies = queue.Queue()
            threading.Thread(
                target=_read_lines, args=(process.stdout, replies), daemon=True
            ).start()
            processes.append((process, controls, replies))
        for process, _controls, replies in processes:
            process.stdin.write(
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n"
            )
            process.stdin.flush()
            assert json.loads(replies.get(timeout=10))["result"]["capabilities"] == {
                "tools": {},
                "resources": {},
            }
        for expected in (("ON", "OFF"), ("OFF", "OFF"), ("ON", "OFF")):
            for (process, controls, replies), label in zip(processes, expected, strict=True):
                if controls == processes[0][1]:
                    controls.write_text(
                        json.dumps(
                            {
                                ENABLE_SMART_ROUTING_ENV_VAR: "0",
                                ENABLE_SUBAGENT_ROUTING_ENV_VAR: "1" if label == "ON" else "0",
                            }
                        )
                    )
                process.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "resources/read",
                            "params": {
                                "uri": statusline.RESOURCE_URI,
                                "_meta": {
                                    statusline.STATE_META_KEY: {
                                        "thread": {"workspace": {"cwd": r"C:\projects\项目目录"}}
                                    }
                                },
                            },
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                process.stdin.flush()
                resource = json.loads(replies.get(timeout=10))["result"]["contents"][0]
                assert f"smart router {label}" in _labels(json.loads(resource["text"]))
                assert "项目目录" in _labels(json.loads(resource["text"]))
    finally:
        for process, controls, _replies in processes:
            process.terminate()
            process.communicate(timeout=5)
            controls.unlink()
            controls.parent.rmdir()
