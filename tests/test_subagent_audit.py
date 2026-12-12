"""Correlate native spawn results without guessing a child's identity."""

import io
import json
import logging
import os
import shlex
import subprocess
import sys

import pytest

from ucode.smart_routing import routing


def _decision(path, call_id):
    routing.write_decision_record(
        path,
        {"session_id": "parent", "tool_use_id": call_id},
        "inspect a file",
        routing.RoutingDecision(model="routed-model"),
        "routed-model",
    )


@pytest.mark.parametrize("model", [None, "routed-model"])
def test_model_alone_does_not_identify_a_child(tmp_path, model):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    _decision(decisions, "pending")

    record = routing.record_subagent_start(
        decisions, audit, {"session_id": "parent", "agent_id": "unrelated", "model": model}
    )

    assert "decision_id" not in record
    assert record.get("matches_router_decision") is None
    assert json.loads(audit.read_text())["agent_id"] == "unrelated"


def test_audit_lock_timeout_is_debug_only(tmp_path, monkeypatch, caplog):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"

    def unavailable_lock(*_args, **_kwargs):
        raise TimeoutError("private lock details")

    # Exercise contention without depending on process scheduling or a real timeout.
    monkeypatch.setattr(routing, "acquire_exclusive_file_lock", unavailable_lock)
    caplog.set_level(logging.DEBUG, logger="ucode")
    record = routing.record_subagent_start(
        decisions, audit, {"session_id": "parent", "agent_id": "child", "model": "routed-model"}
    )

    assert record["agent_id"] == "child"
    assert record.get("matches_router_decision") is None
    assert not audit.exists()
    assert any(
        entry.levelno == logging.DEBUG and "TimeoutError" in entry.getMessage()
        for entry in caplog.records
    )
    assert not any(entry.levelno >= logging.WARNING for entry in caplog.records)
    assert "private lock details" not in caplog.text


@pytest.mark.parametrize("agent", ["claude", "codex"])
@pytest.mark.parametrize("result_first", [False, True])
@pytest.mark.parametrize("actual_model", ["routed-model", "wrong-model"])
def test_spawn_result_identifies_child_independently_of_model(
    tmp_path, agent, result_first, actual_model
):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    for call_id in ("abandoned", "first", "second"):
        _decision(decisions, call_id)
    by_call = {
        row["tool_use_id"]: row["decision_id"]
        for row in map(json.loads, decisions.read_text().splitlines())
    }

    for call_id in ("second", "first"):
        child = call_id + "-child"
        start = {
            "session_id": "parent" if agent == "claude" else child,
            "agent_id": child,
            "model": None if agent == "claude" else actual_model,
        }
        response = (
            {"agentId": child, "resolvedModel": actual_model, "prompt": "private text"}
            if agent == "claude"
            else json.dumps({"agent_id": child})
        )
        result = {
            "session_id": "parent",
            "tool_use_id": call_id,
            "hook_event_name": "PostToolUse",
            "model": "parent-model",
            "tool_response": response,
        }
        events = [
            (routing.record_subagent_start, start),
            (routing.record_subagent_result, result),
        ]
        for record, payload in reversed(events) if result_first else events:
            record(decisions, audit, payload)

    rows = list(map(json.loads, audit.read_text().splitlines()))
    for call_id in ("first", "second"):
        verified = [
            row
            for row in rows
            if row.get("decision_id") == by_call[call_id]
            and row.get("matches_router_decision") is not None
        ]
        assert verified
        assert all(row["agent_id"] == call_id + "-child" for row in verified)
        assert all(row["model"] == actual_model for row in verified)
        assert all(
            row["matches_router_decision"] is (actual_model == "routed-model") for row in verified
        )
    assert not any(row.get("decision_id") == by_call["abandoned"] for row in rows)
    assert "private text" not in audit.read_text()


def test_failed_spawn_is_recorded_without_poisoning_later_results(tmp_path):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    _decision(decisions, "failed")
    _decision(decisions, "later")
    failed = routing.record_subagent_result(
        decisions,
        audit,
        {
            "hook_event_name": "PostToolUseFailure",
            "session_id": "parent",
            "tool_use_id": "failed",
            "error": "private error text",
        },
    )
    assert failed["event"] == "subagent_failure"
    assert failed.get("agent_id") is None
    assert failed.get("matches_router_decision") is None

    later = routing.record_subagent_result(
        decisions,
        audit,
        {
            "hook_event_name": "PostToolUse",
            "session_id": "parent",
            "tool_use_id": "later",
            "tool_response": {"agentId": "later-child", "resolvedModel": "routed-model"},
        },
    )
    assert later["decision_id"] != failed["decision_id"]
    assert later["matches_router_decision"] is True
    assert "private error text" not in audit.read_text()


@pytest.mark.parametrize("identity", ["unknown", "duplicate"])
def test_result_does_not_guess_an_unknown_or_duplicate_call(tmp_path, identity):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    _decision(decisions, "duplicate")
    _decision(decisions, "duplicate")
    record = routing.record_subagent_result(
        decisions,
        audit,
        {
            "hook_event_name": "PostToolUse",
            "session_id": "parent",
            "tool_use_id": identity,
            "tool_response": {"agentId": "child", "resolvedModel": "routed-model"},
        },
    )
    assert "decision_id" not in record


def test_result_never_uses_the_parent_model_as_the_child_model(tmp_path):
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    _decision(decisions, "call")
    record = routing.record_subagent_result(
        decisions,
        audit,
        {
            "hook_event_name": "PostToolUse",
            "session_id": "parent",
            "tool_use_id": "call",
            "model": "routed-model",
            "tool_response": {"agent_id": "child"},
        },
    )
    assert record["decision_id"]
    assert record["model"] is None
    assert record["matches_router_decision"] is None


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_generated_result_hook_records_native_identity(tmp_path, monkeypatch, agent):
    from typer.testing import CliRunner

    from ucode import cli
    from ucode.smart_routing import claude_hooks, claude_routing, codex_hooks, codex_routing, v2

    hooks, recorder = (
        (claude_hooks, claude_routing) if agent == "claude" else (codex_hooks, codex_routing)
    )
    decisions, audit = tmp_path / "decisions.jsonl", tmp_path / "audit.jsonl"
    monkeypatch.setattr(recorder, "DECISIONS_PATH", decisions)
    monkeypatch.setattr(recorder, "AUDIT_PATH", audit)
    # Isolate user configuration; the generated command and recorder stay real.
    monkeypatch.setattr(cli, "effective_environment", lambda **_: {"ENABLE_SMART_ROUTING_V2": "1"})
    _decision(decisions, "call")
    doc = {}
    hooks.sync_smart_routing_hooks(doc, {"workspace": "https://example.com"}, enabled=True)
    launch_hooks = (
        v2._v2_hooks({"workspace": "https://example.com"}, ["routed-model"])
        if agent == "codex"
        else doc["hooks"]
    )
    assert "record-subagent" in json.dumps(launch_hooks["SubagentStart"])
    command = next(
        hook["command"]
        for group in launch_hooks["PostToolUse"]
        for hook in group["hooks"]
        if "record-subagent-result" in hook["command"]
    )
    response = {"agentId": "child", "resolvedModel": "wrong-model"}
    if agent == "codex":
        recorder.record_subagent_start(
            {"session_id": "child", "agent_id": "child", "model": "wrong-model"}
        )
        response = json.dumps({"agent_id": "child"})
    payload = {
        "session_id": "parent",
        "tool_use_id": "call",
        "tool_name": "Agent" if agent == "claude" else "collaboration.spawn_agent",
        "hook_event_name": "PostToolUse",
        "tool_response": response,
    }
    if agent == "claude":
        from ucode.smart_routing import session_env

        monkeypatch.setattr(session_env, "effective_environment", cli.effective_environment)
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        recorder.main(shlex.split(command)[4:])
    else:
        result = CliRunner().invoke(cli.app, shlex.split(command)[1:], input=json.dumps(payload))
        assert result.exit_code == 0, result.output
    recorded = json.loads(audit.read_text().splitlines()[-1])
    assert recorded["agent_id"] == "child"
    assert recorded["tool_use_id"] == "call"
    assert recorded["matches_router_decision"] is False

    hooks.sync_smart_routing_hooks(doc, {"workspace": "https://example.com"}, enabled=False)
    assert "record-subagent-result" not in json.dumps(doc)


@pytest.mark.parametrize(
    "controls,model,matched,notice,tool_name",
    [
        ({}, "routed-model", True, True, "Agent"),
        ({}, "wrong-model", False, False, "Agent"),
        ({}, None, None, False, "Agent"),
        ({"ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI": "0"}, "routed-model", True, False, "Agent"),
        (
            {"ENABLE_SMART_ROUTING_V2": "0", "ENABLE_SMART_ROUTING_SUBAGENT_ONLY": "0"},
            "routed-model",
            None,
            False,
            "Agent",
        ),
        ({}, "routed-model", None, False, "Read"),
    ],
)
def test_installed_claude_result_hook_honors_controls(
    tmp_path, controls, model, matched, notice, tool_name
):
    from ucode.constants import SMART_ROUTING_ENV_KEYS
    from ucode.smart_routing import claude_hooks

    process_home = tmp_path / "subprocess-home"
    app = process_home / ".ucode"
    app.mkdir(parents=True)
    _decision(app / "claude-smart-routing-decisions.jsonl", "call")
    settings = tmp_path / "controls.json"
    settings.write_text(json.dumps(controls))
    # Project code must not shadow the installed hook package.
    shadow = tmp_path / "ucode"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("raise RuntimeError('project package imported')")
    doc = {}
    claude_hooks.sync_smart_routing_hooks(doc, {}, enabled=True)
    command = next(
        hook["command"]
        for group in doc["hooks"]["PostToolUse"]
        for hook in group["hooks"]
        if "record-subagent-result" in hook["command"]
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in SMART_ROUTING_ENV_KEYS and not key.startswith("PYTHON")
    }
    environment.update(
        HOME=str(process_home),
        USERPROFILE=str(process_home),
        UCODE_SESSION_ENV_FILE=str(settings),
        ENABLE_SMART_ROUTING_V2="1",
    )
    result = subprocess.run(
        shlex.split(command),
        input=json.dumps(
            {
                "session_id": "parent",
                "tool_use_id": "call",
                "tool_name": tool_name,
                "hook_event_name": "PostToolUse",
                "tool_response": {"agentId": "child", "resolvedModel": model},
            }
        ),
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    audit = app / "claude-smart-routing-audit.jsonl"
    if controls.get("ENABLE_SMART_ROUTING_V2") == "0" or tool_name == "Read":
        assert not audit.exists()
    else:
        record = json.loads(audit.read_text().splitlines()[-1])
        assert record["matches_router_decision"] is matched
        assert record["agent_id"] == "child"
    if notice:
        assert "routed-model" in json.loads(result.stdout)["systemMessage"]
    else:
        assert not result.stdout
