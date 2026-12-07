"""Offline rejection checks for the Desktop routing probe; no live inference claimed."""

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.integration.utils.codex_desktop_routing import (
    assert_desktop_routing_catalog,
    assert_desktop_routing_evidence,
    assert_desktop_routing_features,
    open_desktop_hook_review,
)
from tests.integration.utils.codex_desktop_routing_hook import without_routing_environment
from tests.integration.utils.harness import clean_environment

ASSIGNMENT = "Read the local file /project/input.txt using a tool; return its contents."
PARENT_MODEL = "system.ai.gpt-5-6-terra"
ROUTER_MODEL = "system.ai.gpt-6-luna"
CHILD_MODEL = "gpt-6-luna"
VALUE = "abc123"


def test_embedded_native_feature_preflight_requires_hooks_and_v2_enabled():
    output = "hooks stable true\nmulti_agent stable true\nmulti_agent_v2 stable true\ncode_mode under development false\n"
    assert assert_desktop_routing_features(output) == {"hooks": True, "multi_agent_v2": True}


@pytest.mark.parametrize(
    "output",
    [
        "hooks stable true\nmulti_agent_v2 stable false\n",
        "hooks stable false\nmulti_agent_v2 stable true\n",
        "hooks stable true\n",
    ],
)
def test_embedded_native_feature_preflight_rejects_disabled_or_missing_flags(output):
    with pytest.raises(AssertionError, match="required native features"):
        assert_desktop_routing_features(output)


@pytest.mark.parametrize("code_mode", [True, None, False])
def test_catalog_prerequisites_follow_production_configure_metadata(code_mode):
    from ucode.agents.codex_catalog import build_codex_catalog

    bundled = {
        "models": [
            {
                "slug": CHILD_MODEL,
                "display_name": "Luna",
                "multi_agent_version": "v2",
                "multi_agent_tools_in_code_mode": code_mode,
            }
        ]
    }
    configured = build_codex_catalog(bundled["models"], [ROUTER_MODEL])
    if code_mode is False:
        with pytest.raises(AssertionError, match="preserved disabled code-mode"):
            assert_desktop_routing_catalog(configured, bundled, [ROUTER_MODEL])
    else:
        capabilities = assert_desktop_routing_catalog(configured, bundled, [ROUTER_MODEL])
        assert capabilities[0]["multi_agent_tools_in_code_mode"] is code_mode


def test_catalog_probe_rejects_missing_native_metadata():
    configured = {"models": [{"slug": ROUTER_MODEL}, {"slug": CHILD_MODEL}]}
    with pytest.raises(AssertionError, match="no native metadata"):
        assert_desktop_routing_catalog(configured, {"models": []}, [ROUTER_MODEL])


def test_catalog_probe_preserves_metadata_when_explicit_feature_selects_v2():
    bundled = {"models": [{"slug": CHILD_MODEL, "multi_agent_version": None}]}
    configured = {
        "models": [
            {"slug": ROUTER_MODEL, "multi_agent_version": None},
            {"slug": CHILD_MODEL, "multi_agent_version": None},
        ]
    }
    capabilities = assert_desktop_routing_catalog(configured, bundled, [ROUTER_MODEL])
    assert capabilities[0]["multi_agent_version"] is None


def test_catalog_probe_rejects_independent_cli_capabilities_missing_from_desktop():
    bundled = {"models": [{"slug": CHILD_MODEL, "multi_agent_version": None}]}
    configured = {
        "models": [
            {"slug": ROUTER_MODEL, "multi_agent_version": "v2"},
            {"slug": CHILD_MODEL, "multi_agent_version": "v2"},
        ]
    }
    with pytest.raises(AssertionError, match="disagrees with Desktop's embedded metadata"):
        assert_desktop_routing_catalog(configured, bundled, [ROUTER_MODEL])


@pytest.mark.parametrize("role", ["AXButton", "AXLink"])
def test_desktop_opens_documented_review_without_guessing_approval(role):
    captures = {}
    clicks = []
    review_surface = [["AXStaticText", "Hooks", "", ""]]
    app = SimpleNamespace(
        session=SimpleNamespace(record=lambda name, value: captures.update({name: value})),
        click=lambda control_role, label: clicks.append((control_role, label)),
        read_tree=lambda: review_surface,
    )
    assert open_desktop_hook_review(app, [[role, "Review hooks", "", ""]])
    assert clicks == [(role, "Review hooks")]
    assert captures["desktop-hook-review-open.json"] == review_surface


def test_desktop_does_not_assume_tui_trust_label():
    assert not open_desktop_hook_review(None, [["AXButton", "Trust all and continue", "", ""]])


def row(kind, **payload):
    return {"type": kind, "payload": payload}


@pytest.fixture
def routing_evidence():
    root = [
        row("session_meta", id="root", originator="Codex Desktop", model_provider="Databricks"),
        row("turn_context", turn_id="parent-turn", model=PARENT_MODEL),
        row("event_msg", type="task_complete", turn_id="parent-turn", last_agent_message=VALUE),
    ]
    child = [
        row(
            "session_meta",
            id="child",
            model_provider="Databricks",
            source={
                "subagent": {
                    "thread_spawn": {
                        "parent_thread_id": "root",
                        "agent_path": "/root/read__sr_on",
                    }
                }
            },
        ),
        root[1],
        row(
            "response_item",
            type="agent_message",
            recipient="/root/read__sr_on",
            content=[{"type": "input_text", "text": "Payload:\n" + ASSIGNMENT}],
        ),
        row("turn_context", turn_id="child-turn", model=CHILD_MODEL),
        row(
            "event_msg",
            type="item_completed",
            turn_id="child-turn",
            item={
                "type": "CommandExecution",
                "status": "completed",
                "exit_code": 0,
                "command": "cat /project/input.txt",
                "aggregated_output": VALUE + "\n",
            },
        ),
        row("event_msg", type="task_complete", turn_id="child-turn", last_agent_message=VALUE),
    ]
    original = {"message": ASSIGNMENT, "task_name": "read", "model": PARENT_MODEL}
    hook = {
        "returncode": 0,
        "explicit_opt_in": True,
        "input": {"session_id": "root", "tool_use_id": "call", "tool_input": original},
        "output": {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "updatedInput": {**original, "task_name": "read__sr_on", "model": CHILD_MODEL},
            }
        },
    }
    decision = {
        "decision_id": "decision",
        "session_id": "root",
        "tool_use_id": "call",
        "task_sha256": hashlib.sha256(ASSIGNMENT.encode()).hexdigest(),
        "task_length": len(ASSIGNMENT),
        "router_model": ROUTER_MODEL,
        "requested_model": CHILD_MODEL,
    }
    option = {"model": ROUTER_MODEL, "harness": "codex"}
    receipt = {
        "status": 200,
        "request": {"task": {"prompt": ASSIGNMENT}, "route_options": [option]},
        "response": {"route_selection": [{"route_option": option}]},
    }
    return {
        "sessions": {"root": root, "child": child},
        "hooks": [hook],
        "decisions": [decision],
        "receipts": [receipt],
    }


def assert_evidence(evidence):
    assert_desktop_routing_evidence(
        **evidence,
        assignment=ASSIGNMENT,
        parent_model=PARENT_MODEL,
        filename="input.txt",
        value=VALUE,
    )


def test_complete_correlated_desktop_routing_evidence(routing_evidence):
    assert_evidence(routing_evidence)


@pytest.mark.parametrize("missing", ["hooks", "decisions", "receipts"])
def test_desktop_requires_full_routing_chain(routing_evidence, missing):
    routing_evidence[missing] = []
    with pytest.raises(AssertionError):
        assert_evidence(routing_evidence)


@pytest.mark.parametrize(
    ("section", "index", "field", "value"),
    [
        ("root", 0, "originator", "cli"),
        ("root", 0, "model_provider", "OpenAI"),
        ("root", 1, "model", CHILD_MODEL),
        ("root", 2, "last_agent_message", "wrong answer"),
        ("child", 0, "model_provider", "OpenAI"),
        ("child", 2, "recipient", "/root/other"),
        ("child", 3, "model", PARENT_MODEL),
        ("child", 4, "turn_id", "parent-turn"),
        ("child", 5, "turn_id", "parent-turn"),
        ("child", 5, "last_agent_message", "wrong answer"),
    ],
)
def test_desktop_rejects_unrelated_or_inherited_completion(
    routing_evidence,
    section,
    index,
    field,
    value,
):
    routing_evidence["sessions"][section][index]["payload"][field] = value
    with pytest.raises(AssertionError):
        assert_evidence(routing_evidence)


@pytest.mark.parametrize(
    "failure",
    [
        "wrong-call",
        "wrong-digest",
        "wrong-rewrite",
        "unchanged-model",
        "failed-hook",
        "not-opted-in",
        "http-failure",
        "unoffered-selection",
        "extra-response",
        "missing-child",
        "missing-file-read",
        "failed-file-read",
        "wrong-file-value",
        "wrong-child-parent",
        "wrong-child-path",
        "wrong-delivery",
        "wrong-task",
        "extra-decision",
        "changed-assignment",
    ],
)
def test_desktop_rejects_broken_correlations(routing_evidence, failure):
    evidence = routing_evidence
    hook = evidence["hooks"][0]
    child = evidence["sessions"]["child"]
    decision = evidence["decisions"][0]
    receipt = evidence["receipts"][0]
    if failure == "wrong-call":
        decision["tool_use_id"] = "unrelated"
    elif failure == "wrong-digest":
        decision["task_sha256"] = "unrelated"
    elif failure == "wrong-rewrite":
        hook["output"]["hookSpecificOutput"]["updatedInput"]["model"] = "other"
    elif failure == "unchanged-model":
        hook["input"]["tool_input"]["model"] = CHILD_MODEL
    elif failure == "failed-hook":
        hook["returncode"] = 1
    elif failure == "not-opted-in":
        hook["explicit_opt_in"] = False
    elif failure == "http-failure":
        receipt["status"] = 503
    elif failure == "unoffered-selection":
        receipt["response"] = {"route_selection": [{"route_option": {"model": "other"}}]}
    elif failure == "extra-response":
        evidence["receipts"].append(copy.deepcopy(receipt))
    elif failure == "missing-child":
        del evidence["sessions"]["child"]
    elif failure == "missing-file-read":
        del child[4]
    elif failure == "failed-file-read":
        child[4]["payload"]["item"]["exit_code"] = 1
    elif failure == "wrong-file-value":
        child[4]["payload"]["item"]["aggregated_output"] = "wrong"
    elif failure == "wrong-child-parent":
        child[0]["payload"]["source"]["subagent"]["thread_spawn"]["parent_thread_id"] = "other"
    elif failure == "wrong-child-path":
        child[0]["payload"]["source"]["subagent"]["thread_spawn"]["agent_path"] = "/root/other"
    elif failure == "wrong-delivery":
        child[2]["payload"]["content"][0]["text"] = "different assignment"
    elif failure == "wrong-task":
        hook["input"]["tool_input"]["message"] = "different assignment"
    elif failure == "extra-decision":
        evidence["decisions"].append({**decision, "decision_id": "extra"})
    elif failure == "changed-assignment":
        hook["output"]["hookSpecificOutput"]["updatedInput"]["message"] = "different assignment"
    with pytest.raises(AssertionError):
        assert_evidence(evidence)


def test_desktop_allows_additional_correlated_native_calls(routing_evidence):
    evidence = routing_evidence
    second_hook = copy.deepcopy(evidence["hooks"][0])
    second_hook["input"]["tool_use_id"] = "second-call"
    second_hook["output"]["hookSpecificOutput"]["updatedInput"]["task_name"] = "second__sr_on"
    evidence["hooks"].append(second_hook)
    evidence["decisions"].append(
        {
            **evidence["decisions"][0],
            "decision_id": "second-decision",
            "tool_use_id": "second-call",
        }
    )
    evidence["receipts"].append(copy.deepcopy(evidence["receipts"][0]))
    second_child = copy.deepcopy(evidence["sessions"]["child"])
    second_child[0]["payload"]["id"] = "second-child"
    second_child[0]["payload"]["source"]["subagent"]["thread_spawn"]["agent_path"] = (
        "/root/second__sr_on"
    )
    second_child[2]["payload"]["recipient"] = "/root/second__sr_on"
    evidence["sessions"]["second"] = second_child
    assert_evidence(evidence)


def test_desktop_cannot_reuse_one_child_for_two_spawn_calls(routing_evidence):
    evidence = routing_evidence
    second = copy.deepcopy(evidence["hooks"][0])
    second["input"]["tool_use_id"] = "second-call"
    evidence["hooks"].append(second)
    evidence["decisions"].append(
        {
            **evidence["decisions"][0],
            "decision_id": "second-decision",
            "tool_use_id": "second-call",
        }
    )
    evidence["receipts"].append(copy.deepcopy(evidence["receipts"][0]))
    with pytest.raises(AssertionError, match="two separate spawn calls"):
        assert_evidence(evidence)


def test_desktop_requires_native_mapping_of_live_selection(routing_evidence):
    routing_evidence["decisions"][0]["router_model"] = "system.ai.gpt-6-1-sol"
    receipt = routing_evidence["receipts"][0]
    option = {"model": "system.ai.gpt-6-1-sol", "harness": "codex"}
    receipt["request"]["route_options"] = [option]
    receipt["response"]["route_selection"] = [{"route_option": option}]
    with pytest.raises(AssertionError, match="live gateway selection"):
        assert_evidence(routing_evidence)


def test_prototype_strips_inherited_routing_controls():
    assert without_routing_environment(
        {
            "HOME": "/isolated",
            "SMART_ROUTER_CONFIG_VERSION": "subagent_orch_v0",
            "ENABLE_SMART_ROUTING_V2": "1",
            "ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI": "1",
            "UCODE_SESSION_ENV_FILE": "/parent/session",
            "UCODE_SMART_ROUTER_PYTHON": "/parent/python",
        }
    ) == {"HOME": "/isolated"}


def test_prototype_off_runs_real_ug_without_inheriting_parent_routing(tmp_path):
    adapter = Path(__file__).parent / "integration/utils/codex_desktop_routing_hook.py"
    evidence = tmp_path / "hook.jsonl"
    environment = clean_environment(tmp_path)
    environment.update(
        {"SMART_ROUTER_CONFIG_VERSION": "subagent_orch_v0", "ENABLE_SMART_ROUTING_V2": "1"}
    )
    payload = {
        "session_id": "root",
        "tool_use_id": "call",
        "tool_name": "spawn_agent",
        "tool_input": {"task_name": "read", "message": ASSIGNMENT, "model": PARENT_MODEL},
    }
    result = subprocess.run(
        [
            sys.executable,
            str(adapter),
            "--evidence",
            str(evidence),
            "--",
            sys.executable,
            "-m",
            "ucode.cli",
            "codex-router-hook",
            "route-subagent",
        ],
        input=json.dumps(payload),
        env=environment,
        capture_output=True,
        text=True,
        timeout=45,
        check=True,
    )
    record = json.loads(evidence.read_text())
    output = json.loads(result.stdout)["hookSpecificOutput"]["updatedInput"]
    assert output["model"] == PARENT_MODEL
    assert output["message"] == ASSIGNMENT
    assert output["task_name"].endswith("__sr_off")
    assert record["explicit_opt_in"] is False and record["returncode"] == 0
    assert not (tmp_path / ".ucode/codex-smart-routing-decisions.jsonl").exists()


def test_production_router_failure_preserves_native_model(monkeypatch):
    from ucode.smart_routing import codex_routing

    payload = {
        "session_id": "root",
        "tool_use_id": "call",
        "tool_name": "spawn_agent",
        "tool_input": {"task_name": "read", "message": ASSIGNMENT, "model": PARENT_MODEL},
    }
    original = copy.deepcopy(payload)
    monkeypatch.setattr(
        codex_routing,
        "request_routing_decision",
        lambda *args, **kwargs: (None, "router returned HTTP 503"),
    )
    assert (
        codex_routing.route_pre_tool_use(
            payload,
            workspace="https://workspace.example",
            token="synthetic",
            available_models=[ROUTER_MODEL],
        )
        is None
    )
    assert payload == original
