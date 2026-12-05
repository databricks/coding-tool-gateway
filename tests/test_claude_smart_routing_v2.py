"""Tests for Claude's experimental first-prompt PTY routing path."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from ucode.agents import claude
from ucode.smart_routing import (
    claude_hooks,
    routing,
    session_log,
    v2,
)

if sys.platform != "win32":
    from ucode.smart_routing import claude_pty

requires_pty = pytest.mark.skipif(
    sys.platform == "win32", reason="Claude PTY routing is POSIX-only"
)


@pytest.fixture(autouse=True)
def _isolate_session_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(session_log, "LOG_DIR", tmp_path / "sessions")


_EXPLANATION = {
    "selected_model": "model-b",
    "summary": "Chosen for lower expected cost.",
    "task_understanding": [],
    "models": [
        {
            "id": "model-b",
            "name": "Selected model",
            "selected": True,
            "considered": True,
            "reason": "Best expected fit.",
        },
        {
            "id": "alternative",
            "name": "Alternative",
            "selected": False,
            "considered": False,
            "reason": "Excluded by the routing policy.",
        },
    ],
}


@pytest.mark.parametrize(
    "explanation",
    [
        *[
            pytest.param(
                {
                    **_EXPLANATION,
                    **(
                        {"selected_model": model_id}
                        if field == "selected_model"
                        else {
                            "models": [
                                {**_EXPLANATION["models"][0], "id": model_id},
                                _EXPLANATION["models"][1],
                            ]
                        }
                    ),
                },
                id=f"model-{case}-{field}",
            )
            for field in ["selected_model", "candidate_id"]
            for case, model_id in [("ansi", "\x1b[35mmodel-b\x1b[0m"), ("control", "model-b\x00")]
        ],
        *[
            pytest.param(
                {
                    **_EXPLANATION,
                    "models": [
                        {**_EXPLANATION["models"][0], field: value},
                        _EXPLANATION["models"][1],
                    ],
                },
                id=case,
            )
            for case, field, value in [
                ("boolean-quality", "quality_estimate", True),
                ("boolean-score", "routing_score", False),
                ("negative-cost", "estimated_cost_usd", -0.1),
                ("breakdown-array", "components", []),
                ("breakdown-boolean", "components", {"quality": True}),
                ("breakdown-nonfinite", "difference_from_winner", {"cost": float("nan")}),
                ("breakdown-invalid-key", "components", {"cost\n": 1}),
                ("breakdown-too-many", "components", {f"field{i}": i for i in range(9)}),
            ]
        ],
        pytest.param(
            {**_EXPLANATION, "models": _EXPLANATION["models"][:1]},
            id="missing-model",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    _EXPLANATION["models"][0],
                    {**_EXPLANATION["models"][1], "id": "unoffered"},
                ],
            },
            id="unoffered-model",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    _EXPLANATION["models"][0],
                    {**_EXPLANATION["models"][1], "id": "model-b", "considered": True},
                    _EXPLANATION["models"][1],
                ],
            },
            id="duplicate-model",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    *_EXPLANATION["models"],
                    {
                        "id": "unoffered",
                        "name": "Unoffered model",
                        "selected": False,
                        "considered": True,
                        "reason": "Outside the offered menu.",
                    },
                ],
            },
            id="extra-model",
        ),
        pytest.param("invalid", id="invalid-json"),
        pytest.param("[]", id="array"),
        pytest.param(
            json.dumps(
                {
                    **_EXPLANATION,
                    "models": [
                        {**_EXPLANATION["models"][0], "estimated_cost_usd": float("nan")},
                        _EXPLANATION["models"][1],
                    ],
                }
            ),
            id="nonfinite-json",
        ),
        pytest.param(
            json.dumps({**_EXPLANATION, "evidence": {"audit": "x" * 65536}}),
            id="oversized-json",
        ),
        pytest.param("[" * 2000 + "0" + "]" * 2000, id="deeply-nested"),
        pytest.param(
            {**_EXPLANATION, "evidence": {"audit": "x" * 65536}},
            id="oversized-object",
        ),
        pytest.param(
            {key: value for key, value in _EXPLANATION.items() if key != "task_understanding"},
            id="missing-task-understanding",
        ),
        pytest.param(
            {**_EXPLANATION, "task_understanding": [""]},
            id="empty-task-understanding-item",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    {**_EXPLANATION["models"][0], "name": ""},
                    _EXPLANATION["models"][1],
                ],
            },
            id="empty-model-name",
        ),
        pytest.param(
            {**_EXPLANATION, "selected_model": "alternative"},
            id="invalid-selected-model",
        ),
        pytest.param(
            {**_EXPLANATION, "session_id": "s\x1b[31m1"},
            id="identity-ansi",
        ),
        pytest.param(
            {**_EXPLANATION, "tool_use_id": "t\x00"},
            id="identity-control",
        ),
        pytest.param(
            {**_EXPLANATION, "session_id": "s" * 257},
            id="identity-too-long",
        ),
        pytest.param(
            {**_EXPLANATION, "tool_use_id": 1},
            id="identity-nonstring",
        ),
        pytest.param(
            {**_EXPLANATION, "evidence": {"session_id": []}},
            id="evidence-identity-nonstring",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    _EXPLANATION["models"][0],
                    {**_EXPLANATION["models"][1], "selected": True, "considered": True},
                ],
            },
            id="double-selected",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    {**_EXPLANATION["models"][0], "considered": False},
                    _EXPLANATION["models"][1],
                ],
            },
            id="selected-not-considered",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    {**_EXPLANATION["models"][0], "selected": 1},
                    _EXPLANATION["models"][1],
                ],
            },
            id="nonbool-selected",
        ),
        pytest.param(
            {
                **_EXPLANATION,
                "models": [
                    _EXPLANATION["models"][0],
                    {**_EXPLANATION["models"][1], "considered": 1},
                ],
            },
            id="nonbool-considered",
        ),
    ],
)
def test_parse_routing_explanation_rejects_invalid_metadata(explanation):
    assert (
        routing._parse_routing_explanation(
            explanation,
            "system.ai.model-b",
            (("system.ai.model-b", "claude"), ("system.ai.alternative", "claude")),
        )
        is None
    )


def test_explanation_sanitizes_allowlisted_fields_without_mutating_input():
    selected = {
        **_EXPLANATION["models"][0],
        "name": " \x1b[34mSelected\x1b[0m model ",
        "reason": " Best\x01 fit ",
        "quality_estimate": 0.91,
        "estimated_cost_usd": 0.24,
        "routing_score": -0.1,
        "components": {"quality": 0.91},
        "difference_from_winner": {"quality": -0.09},
        "internal_trace": {"discard": "this"},
    }
    alternative = {
        **_EXPLANATION["models"][1],
        "internal_trace": "discard this too",
    }
    explanation = {
        **_EXPLANATION,
        "summary": "\x1b[31mSummary\x1b[0m\x01more\n" + "x" * 2050,
        "task_understanding": ["\x1b[32mStep\x1b[0m\x00 two"],
        "recipe": {"malformed": "unused optional metadata"},
        "formula": "formula\x7f text",
        "session_id": "s1",
        "tool_use_id": "t1",
        "evidence": {
            "session_id": "s1",
            "tool_use_id": "t1",
            "internal_trace": "discard this",
        },
        "internal_trace": "discard this",
        "models": [selected, alternative],
    }
    original = json.loads(json.dumps(explanation))

    normalized = routing._parse_routing_explanation(
        explanation,
        "system.ai.model-b",
        (("system.ai.model-b", "claude"), ("system.ai.alternative", "claude")),
    )

    assert normalized is not None
    summary_prefix = "Summary more "
    assert normalized["summary"] == summary_prefix + "x" * (2000 - len(summary_prefix))
    assert normalized["task_understanding"] == ["Step two"]
    assert "recipe" not in normalized
    assert normalized["formula"] == "formula text"
    assert normalized["models"] == [
        {
            "id": "model-b",
            "name": "Selected model",
            "selected": True,
            "considered": True,
            "reason": "Best fit",
            "quality_estimate": 0.91,
            "estimated_cost_usd": 0.24,
            "routing_score": -0.1,
            "components": {"quality": 0.91},
            "difference_from_winner": {"quality": -0.09},
        },
        {
            "id": "alternative",
            "name": "Alternative",
            "selected": False,
            "considered": False,
            "reason": "Excluded by the routing policy.",
        },
    ]
    assert normalized["session_id"] == "s1"
    assert normalized["tool_use_id"] == "t1"
    assert normalized["evidence"] == {
        "session_id": "s1",
        "tool_use_id": "t1",
    }
    assert set(normalized) == {
        "selected_model",
        "summary",
        "task_understanding",
        "models",
        "formula",
        "session_id",
        "tool_use_id",
        "evidence",
    }
    assert explanation == original

    null_identity = {
        **_EXPLANATION,
        "session_id": None,
        "tool_use_id": None,
        "evidence": {"session_id": None, "tool_use_id": None},
    }
    normalized_null_identity = routing._parse_routing_explanation(
        null_identity,
        "system.ai.model-b",
        (("system.ai.model-b", "claude"), ("system.ai.alternative", "claude")),
    )
    assert normalized_null_identity is not None
    assert normalized_null_identity["session_id"] is None
    assert normalized_null_identity["tool_use_id"] is None
    assert normalized_null_identity["evidence"] == {"session_id": None, "tool_use_id": None}


@pytest.mark.parametrize("catalog_size", [128, 129, 256])
def test_claude_route_options_keep_latest_families_within_api_limit(catalog_size):
    preferred = [
        "global.anthropic.claude-opus-5-5",
        "us.anthropic.claude-sonnet-5-5",
        "us.anthropic.claude-haiku-5-5",
    ]
    models = [
        "anthropic.claude-opus-5-5",
        "anthropic.claude-sonnet-5-5",
        "anthropic.claude-haiku-5-5",
        *(f"anthropic.claude-sonnet-4-{index}" for index in range(catalog_size - 6)),
    ]
    models += preferred

    options = v2._claude_route_options(models)
    offered = [model for model, _harness in options]

    assert len(options) == 128
    assert set(preferred) <= set(offered) <= set(models)
    assert all(harness == "claude" for _model, harness in options)
    if catalog_size == routing.MAX_ROUTE_OPTIONS:
        assert offered == models


def _plugin_agent_models(plugin_dir: Path) -> set[str]:
    models = set()
    for agent_path in (plugin_dir / "agents").glob("*.md"):
        model_line = next(
            line for line in agent_path.read_text().splitlines() if line.startswith("model: ")
        )
        model = model_line.removeprefix("model: ")
        models.add(json.loads(model) if model.startswith('"') else model)
    return models


@requires_pty
class TestDirectModelCommand:
    @pytest.mark.parametrize(
        "name",
        ["system.ai.claude-opus-4-8[1m]", "databricks-claude-sonnet-5", "opus"],
    )
    def test_accepts_model_names(self, name):
        assert claude_pty.valid_model_name(name)

    @pytest.mark.parametrize("name", ["", "a b", "a\nb", "x" * 201, None])
    def test_rejects_unsafe_model_names(self, name):
        assert not claude_pty.valid_model_name(name)


class TestFirstPromptHook:
    @requires_pty
    def test_renders_boxed_router_notice(self):
        model = "system.ai.claude-sonnet-4-6[1m]"
        reason = "Routed to Sonnet because the task is narrowly scoped."
        result = claude_pty.first_prompt_hook_output(
            {"action": "block", "model": model, "rationale": reason}
        )

        assert result == {
            "decision": "block",
            "reason": v2.format_routing_notice(model, reason),
        }

    @requires_pty
    def test_omits_reason_when_router_returns_none(self):
        result = claude_pty.first_prompt_hook_output(
            {"action": "block", "model": "system.ai.claude-sonnet-5"}
        )

        assert "Reason" not in result["reason"]

    @requires_pty
    def test_displays_catalog_name_while_retaining_routable_model(self):
        result = claude_pty.first_prompt_hook_output(
            {
                "action": "block",
                "model": "anthropic-aigw-77df06ea-system.ai.glm-5-3-flash",
                "display_model": "GLM 5.3 Flash",
            }
        )

        assert "Selected Model : GLM 5.3 Flash" in result["reason"]
        assert "anthropic-aigw-77df06ea" not in result["reason"]

    @requires_pty
    def test_blocks_once_then_allows_replay(self, tmp_path):
        socket_path = tmp_path / "first.sock"
        blocked: list[tuple[str, str]] = []
        stop = threading.Event()
        ready = threading.Event()
        claude_pty.serve_first_prompt_socket(
            socket_path,
            lambda _prompt: claude_pty.FirstPromptRoute(
                model="sonnet", display_model="sonnet", rationale="Selected for a narrow task."
            ),
            lambda prompt, model: blocked.append((prompt, model)),
            stop,
            # Wait on [READY], logged after listen(); the socket file exists from bind().
            log=lambda message: ready.set() if message.startswith("[READY]") else None,
        )
        try:
            assert ready.wait(5)
            first = claude_pty.request_first_prompt_route(
                socket_path, {"session_id": "s1", "prompt": "fix the parser"}
            )
            replay = claude_pty.request_first_prompt_route(
                socket_path, {"session_id": "s1", "prompt": "fix the parser"}
            )
            assert first == {
                "action": "block",
                "model": "sonnet",
                "display_model": "sonnet",
                "rationale": "Selected for a narrow task.",
            }
            assert replay == {"action": "allow"}
            assert blocked == [("fix the parser", "sonnet")]
        finally:
            stop.set()

    def test_first_prompt_hook_is_per_launch(self):
        settings = {
            "hooks": {
                "PreToolUse": [{"hooks": [{"command": "user-policy"}]}],
                "UserPromptSubmit": [
                    {"hooks": [{"command": "ucode claude-router-hook route-first-prompt"}]}
                ],
            }
        }
        claude_hooks.sync_first_prompt_hook(settings, "/bin/ug")
        claude_hooks.sync_first_prompt_hook(settings, "/bin/ug")
        command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        assert command == "/bin/ug claude-router-hook route-first-prompt"
        assert len(settings["hooks"]["UserPromptSubmit"]) == 1
        assert "user-policy" in str(settings["hooks"]["PreToolUse"])


class TestV2Launch:
    @pytest.fixture(autouse=True)
    def _isolate_gateway_cache_io(self, monkeypatch):
        # Native cache I/O is covered by TestGatewayModelsCache; these tests own routing.
        monkeypatch.setattr(claude, "_refresh_gateway_models_cache", Mock(return_value=None))

    def test_strips_gateway_prefix_for_interposer(self):
        model = "anthropic-aigw-73ea02b2-system.ai.glm-5-2"
        assert v2._unwrapped_claude_model_id(model) == "system.ai.glm-5-2"


class TestSavingsModelServices:
    def test_prices_routable_and_main_models_by_system_ai_name(self):
        services = v2._savings_model_services(
            [
                "system.ai.claude-opus-4-8[1m]",
                "anthropic-aigw-73ea02b2-system.ai.glm-5-2",
                "databricks-claude-sonnet-5",
                "opus",
                None,
            ],
            {
                "env": {
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": "system.ai.claude-opus-5-5",
                    "ANTHROPIC_MODEL": "system.ai.gpt-6.1-sol[1m]",
                    "UNRELATED": "system.ai.not-a-main-model",
                }
            },
        )

        assert services == [
            "system.ai.claude-opus-4-8",
            "system.ai.claude-opus-5-5",
            "system.ai.claude-sonnet-5",
            "system.ai.glm-5-2",
            "system.ai.gpt-6.1-sol",
        ]


class TestSubagentRouting:
    def test_mod_replaces_legacy_pretooluse_hook_and_preserves_user_hooks(self):
        settings = {
            "hooks": {
                "PreToolUse": [
                    {"hooks": [{"command": "user-policy"}]},
                    {"hooks": [{"command": "ug claude-router-hook route-subagent"}]},
                ]
            }
        }

        claude_hooks.sync_smart_routing_hooks(settings, {"workspace": "https://x"}, enabled=True)

        assert settings["hooks"]["PreToolUse"] == [{"hooks": [{"command": "user-policy"}]}]
        assert "session-start" in str(settings["hooks"]["SessionStart"])
        assert "record-subagent" in str(settings["hooks"]["SubagentStart"])

    def test_writes_routed_agents_as_launch_scoped_plugin(self, tmp_path):
        plugin_dir = tmp_path / "routing-plugin"
        models = ["databricks-claude-opus-4-8", "system.ai.glm-5-3", "system.ai.gpt-5-6-sol"]

        v2._write_routed_claude_plugin(plugin_dir, models)

        manifest = json.loads((plugin_dir / ".claude-plugin" / "plugin.json").read_text())
        assert manifest["name"] == "ug-smart-router"
        assert _plugin_agent_models(plugin_dir) == {
            "system.ai.claude-opus-4-8",
            "system.ai.glm-5-3",
            "system.ai.gpt-5-6-sol[1m]",
        }
        for model in models:
            slug = v2._routed_claude_agent_slug(model)
            agent = (plugin_dir / "agents" / f"{slug}.md").read_text()
            assert f"name: {json.dumps(slug)}" in agent
            assert v2.CLAUDE_ROUTED_AGENT_PROMPT in agent
            assert v2._routed_claude_agent_name(model) == f"{manifest['name']}:{slug}"

    def test_leaves_non_claude_custom_agent_model_unchanged(self):
        definitions = v2._routed_claude_agent_definitions(["catalog.schema.gpt-5"])

        assert next(iter(definitions.values()))["model"] == "catalog.schema.gpt-5"

    def test_maps_gateway_claude_ids_to_known_model_metadata(self):
        assert v2._claude_model_overrides(
            [
                "system.ai.claude-opus-4-8",
                "databricks-claude-sonnet-5",
                "catalog.schema.gpt-5",
            ]
        ) == {
            "claude-opus-4-8": "system.ai.claude-opus-4-8",
            "claude-sonnet-5": "system.ai.claude-sonnet-5",
        }


@requires_pty
class TestPtyFlow:
    def test_direct_switch_restore_and_replay(self, tmp_path):
        fake_claude = tmp_path / "fake_claude.py"
        capture = tmp_path / "capture.json"
        restored = tmp_path / "restored"
        socket_path = tmp_path / "first.sock"
        fake_claude.write_text(
            """
import json
import os
import socket
import sys
import tty
from pathlib import Path

socket_path = sys.argv[1]
capture_path = Path(sys.argv[2])
restored_path = Path(sys.argv[3])
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.connect(socket_path)
client.sendall((json.dumps({
    "method": "route_first_prompt",
    "prompt": "fix\\nthe parser",
    "session_id": "s1",
}) + "\\n").encode())
response = client.makefile("rb").readline()
client.close()
assert json.loads(response)["action"] == "block"
print("Smart Routing blocked the prompt", flush=True)
tty.setraw(0)

def read_until(suffix):
    data = b""
    while not data.endswith(suffix):
        data += os.read(0, 1)
    return data

model_command = read_until(b"\\r")
print("Set model to system.ai.claude-sonnet-5", flush=True)
replayed = read_until(b"\\x1b[201~\\r")
capture_path.write_text(json.dumps({
    "command": model_command.decode(),
    "replayed": replayed.decode(),
    "restored_before_replay": restored_path.exists(),
}))
""".lstrip()
        )
        result = claude_pty.run_claude_pty(
            [
                sys.executable,
                str(fake_claude),
                str(socket_path),
                str(capture),
                str(restored),
            ],
            route_prompt=lambda _prompt: claude_pty.FirstPromptRoute(
                model="system.ai.claude-sonnet-5",
                display_model="system.ai.claude-sonnet-5",
                rationale="",
            ),
            socket_path=socket_path,
            restore_model_setting=lambda: restored.write_text("restored"),
        )

        assert result == 0
        captured = json.loads(capture.read_text())
        # Claude Code 2.1.295+ keeps the blocked prompt in the input box, so both
        # writes start with Ctrl-U presses that clear it.
        for key, payload in (
            ("command", "/model system.ai.claude-sonnet-5\r"),
            ("replayed", "\x1b[200~fix\nthe parser\x1b[201~\r"),
        ):
            written = captured[key]
            assert written.endswith(payload)
            clear = written[: -len(payload)]
            assert clear and set(clear) == {"\x15"}, f"{key} must start with Ctrl-U presses"
        assert captured["restored_before_replay"] is True
