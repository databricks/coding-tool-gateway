import copy
import json
import runpy
from pathlib import Path

import pytest

PROBE = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/cowork-inference/macos/routing_probe.py")
)


@pytest.fixture
def evidence():
    task = {
        "expected": "323",
        "override": True,
        "parentModel": "system.ai.claude-haiku-4-5",
        "targetModel": "system.ai.claude-sonnet-4-5",
    }
    root = [
        {
            "message": {
                "role": "assistant",
                "model": "claude-haiku-4-5-20251001",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Agent",
                        "id": "call-1",
                        "input": {"prompt": "Calculate"},
                    }
                ],
            }
        },
        {
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "call-1", "content": "323"}],
            }
        },
        {
            "message": {
                "role": "assistant",
                "model": "claude-haiku-4-5-20251001",
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "323"}],
            }
        },
    ]
    children = [
        [
            {
                "message": {
                    "role": "assistant",
                    "model": "claude-sonnet-4-5-20250929",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "323"}],
                }
            }
        ]
    ]
    events = [{"hook_event_name": "PreToolUse", "tool_use_id": "call-1"}]
    return root, children, events, task


def test_requires_native_spawn_child_completion_and_model_evidence(evidence):
    result = PROBE["evaluate"](*evidence)
    assert result["status"] == "passed"
    assert result["parentModels"] == ["claude-haiku-4-5-20251001"]
    assert result["childModels"] == ["claude-sonnet-4-5-20250929"]


@pytest.mark.parametrize("missing", ["spawn", "child", "hook", "completion", "tool_success"])
def test_answer_alone_cannot_establish_routing_support(evidence, missing):
    root, children, events, task = copy.deepcopy(evidence)
    if missing == "spawn":
        root = root[-1:]
    elif missing == "child":
        children = []
    elif missing == "hook":
        events[0]["tool_use_id"] = "unrelated-call"
    elif missing == "completion":
        children[0][0]["message"].pop("stop_reason")
    else:
        root[1]["message"]["content"][0]["is_error"] = True
    assert PROBE["evaluate"](root, children, events, task)["status"] == "failed"


def test_rejects_a_child_that_ignored_model_override(evidence):
    root, children, events, task = copy.deepcopy(evidence)
    children[0][0]["message"]["model"] = task["parentModel"]
    result = PROBE["evaluate"](root, children, events, task)
    assert result["status"] == "failed"
    assert "child model" in result["error"]


def test_rejects_parent_model_change(evidence):
    root, children, events, task = copy.deepcopy(evidence)
    root[-1]["message"]["model"] = task["targetModel"]
    result = PROBE["evaluate"](root, children, events, task)
    assert result["status"] == "failed"
    assert "Parent model" in result["error"]


def test_native_transcript_discovery_excludes_desktop_event_stream(tmp_path):
    folder = tmp_path / ".claude/projects/session"
    folder.mkdir(parents=True)
    root = folder / "root.jsonl"
    root.write_text(
        json.dumps({"sessionId": "root", "message": {"role": "user", "content": "probe"}})
    )
    (tmp_path / "desktop-events.jsonl").write_bytes(root.read_bytes())
    transcripts = PROBE["native_transcripts"](tmp_path, 0)
    assert [path for path, _ in transcripts] == [root]


def test_child_correlation_uses_native_receipt_when_prompt_marker_is_omitted(tmp_path):
    root_path = tmp_path / "session/root.jsonl"
    root = [{"toolUseResult": {"agentId": "actual-child"}}]
    expected = (
        tmp_path / "session/root/subagents/agent-actual-child.jsonl",
        [
            {
                "agentId": "actual-child",
                "message": {"role": "user", "content": "Calculate 17 times 19"},
            }
        ],
    )
    unrelated = (tmp_path / "session/root/subagents/agent-other.jsonl", [{"agentId": "other"}])
    assert PROBE["spawned_children"]([expected, unrelated], root_path, root, []) == [expected]
