"""Offline negative controls for the live CUJ's native-session evidence reader."""

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.e2e_cuj.helpers import tui_request_recorder
from tests.e2e_cuj.helpers.constants import CLAUDE, CODEX, INFERENCE_PATHS
from tests.e2e_cuj.helpers.evidence import (
    BaseCujHelper,
    ClaudeCujHelper,
    CodexCujHelper,
    SessionEvidence,
    assert_claude_headless_model,
    assert_inference_evidence,
    canonical_model,
    completed_turn,
    get_cuj_helper,
    task_inference_request,
)
from tests.e2e_cuj.helpers.tui_request_recorder import RecordedRequest, RecordedResponse
from tests.e2e_cuj.test_cuj4_smart_routing import (
    _claude_savings_matches_selection,
    _codex_savings_matches_selection,
    _smart_router_band_hidden,
    _smart_router_band_shown,
    _smart_router_hint_shown,
    _smart_router_logs_shown,
    _smart_router_usage_shown,
)
from tests.integration.utils.evidence import FileTask, read_jsonl
from tests.integration.utils.provider_catalog import MODEL_SERVICE_PARENT_SCHEMA_HEADER


@pytest.mark.parametrize(
    "delivery_workspace", ["https://ws.example.com", "https://other.example.com"]
)
def test_recorder_retargets_only_current_workspace_mcp_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delivery_workspace: str
):
    upstream = "https://ws.example.com"
    state_path = tmp_path / ".ucode" / "state.json"
    state_path.parent.mkdir(exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "current_workspace": upstream,
                "workspaces": {upstream: {"managed_mcp_servers": []}},
                "user_mcp_delivery": {"workspace": delivery_workspace, "servers": []},
            }
        )
    )
    monkeypatch.setattr(tui_request_recorder, "WORKSPACE_POLICY_PATH", tmp_path / "no-policy")

    with tui_request_recorder.TuiRequestRecorder(upstream) as recorder:
        recorder.retarget_session(tmp_path)
        state = json.loads(state_path.read_text())
        assert state["current_workspace"] == recorder.url
        assert state["workspaces"][recorder.url] == state["workspaces"][upstream]
        assert state["user_mcp_delivery"]["workspace"] == (
            recorder.url if delivery_workspace == upstream else delivery_workspace
        )


def test_recorder_retargets_machine_mcp_urls_with_session(tmp_path, monkeypatch):
    upstream = "https://ws.example.com"
    managed = tmp_path / "managed_config.toml"
    original = (
        f'[mcp_servers.fixture]\nurl = "{upstream}/mcp"\n'
        f'[mcp_servers.other]\nurl = "{upstream}.evil/mcp"\n'
    )
    managed.write_text(original)
    state_path = tmp_path / ".ucode" / "state.json"
    state_path.parent.mkdir(exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "current_workspace": upstream,
                "workspaces": {
                    upstream: {
                        "managed_file_fingerprints": {
                            "codex": {"path": str(managed), "fingerprint": {"exists": False}}
                        }
                    }
                },
            }
        )
    )
    backup_dir = state_path.parent / "managed-backups"
    backup_dir.mkdir()
    snapshot = backup_dir / "codex.last-applied.toml"
    snapshot.write_text(original)
    manifest_path = backup_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 1,
                "files": {
                    "codex": {
                        "path": str(managed),
                        "last_applied_file": snapshot.name,
                        "last_applied_sha256": hashlib.sha256(original.encode()).hexdigest(),
                    }
                },
            }
        )
    )
    monkeypatch.setattr(tui_request_recorder, "WORKSPACE_POLICY_PATH", tmp_path / "no-policy")
    monkeypatch.setattr(tui_request_recorder, "MANAGED_PATHS", (managed,))

    def copy_managed(argv, *, check):
        assert argv[:2] == ["sudo", "cp"] and check
        Path(argv[3]).write_text(Path(argv[2]).read_text())

    monkeypatch.setattr(tui_request_recorder.subprocess, "run", copy_managed)
    with tui_request_recorder.TuiRequestRecorder(upstream) as recorder:
        recorder.retarget_session(tmp_path)
        assert f'url = "{recorder.url}/mcp"' in managed.read_text()
        assert f'url = "{upstream}.evil/mcp"' in managed.read_text()
        assert f'url = "{upstream}/mcp"' not in managed.read_text()
        assert snapshot.read_text() == managed.read_text()
        assert snapshot.read_bytes() == managed.read_bytes()
        assert json.loads(manifest_path.read_text())["files"]["codex"]["last_applied_sha256"] == (
            hashlib.sha256(managed.read_bytes()).hexdigest()
        )
        assert json.loads(state_path.read_text())["workspaces"][recorder.url][
            "managed_file_fingerprints"
        ]["codex"]["fingerprint"]["exists"]


def test_cuj4_savings_matches_the_selection_in_the_native_footer_not_quoted_prose():
    prompt = "› Ask Codex to do anything\n\n"
    estimate = "smart router ON · est. saved $0.53 (53% vs main model) · Main model"
    for footer in (
        estimate,
        estimate.replace("$0.53", "$0.00"),
        estimate.replace("est. saved", "est. extra cost"),
        "smart router ON ·\n est. saved <$0.01 (0% vs main\n model) · Main model",
    ):
        assert _codex_savings_matches_selection(prompt + footer, model_changed=True)
        assert not _codex_savings_matches_selection(prompt + footer, model_changed=False)
    unchanged = estimate + "\n\n" + prompt + "smart router ON · Main model"
    assert _codex_savings_matches_selection(unchanged, model_changed=False)
    assert not _codex_savings_matches_selection(unchanged, model_changed=True)
    for model_changed in (False, True):
        assert not _codex_savings_matches_selection(estimate, model_changed=model_changed)
        assert not _codex_savings_matches_selection(
            prompt + estimate.replace("ON", "OFF"), model_changed=model_changed
        )


def test_cuj4_claude_savings_requires_numeric_native_band_or_cost_line():
    footer = "❯ \n────────────────────\nAuto (Sonnet) · smart router ON\n"
    band = "💰 Est. saved with smart routing $0.53 (53%) — Unity Gateway Smart Router v1\n"
    for row in (
        band,
        band.replace("$0.53", "<$0.01").replace("53%", "0%"),
        band.replace("$0.53", "$0.00"),
        band.replace("💰 Est. saved with smart routing", "Smart routing cost").replace(
            "(53%)", "more (53%)"
        ),
    ):
        screen = row + "────────────────────\n" + footer
        assert _claude_savings_matches_selection(screen, model_changed=True)
        assert not _claude_savings_matches_selection(screen, model_changed=False)
    for label in ("savings", "extra cost"):
        assert _claude_savings_matches_selection(
            footer + f"Total cost: $0.80 · {label}: $0.53\n", model_changed=True
        )
        assert _claude_savings_matches_selection(footer + f" {label}: <$0.01\n", model_changed=True)
    assert _claude_savings_matches_selection(footer, model_changed=False)
    for screen in (
        band,
        footer,
        band + "The assistant quoted a savings row.\n" + footer,
        band.replace("$0.53", "$unknown") + "────────────────────\n" + footer,
        (band + "────────────────────\n" + footer).replace("router ON", "router OFF"),
        band + "❯ old prompt\nAssistant reply\n" + footer,
    ):
        assert not _claude_savings_matches_selection(screen, model_changed=True)


@pytest.mark.parametrize("enabled, first_prompt", [(True, True), (True, False), (False, False)])
def test_cuj4_status_band_requires_current_state_and_scope(enabled, first_prompt):
    state = "ON" if enabled else "OFF"
    trailer = (
        ("— routing first prompt + subagents" if first_prompt else "— routing subagents")
        if enabled
        else "— Reenable with '/smart-router on'"
    )
    tui = SimpleNamespace(
        screen=SimpleNamespace(display=[f"unity gateway smart router  {state}  {trailer}    [-]"])
    )
    assert _smart_router_band_shown(tui, enabled=enabled, first_prompt=first_prompt)
    assert not _smart_router_band_shown(tui, enabled=not enabled, first_prompt=first_prompt)
    if enabled:
        assert not _smart_router_band_shown(tui, enabled=enabled, first_prompt=not first_prompt)
    tui.screen.display = [f"Smart Router is {state.lower()} for this session."]
    assert not _smart_router_band_shown(tui, enabled=enabled, first_prompt=first_prompt)


@pytest.mark.parametrize("state", ["ON", "OFF"])
def test_cuj4_band_hidden_ignores_the_hint_row_and_toggle_reply(state):
    tui = SimpleNamespace(
        screen=SimpleNamespace(
            display=[f"unity gateway smart router  {state}  — routing subagents"]
        )
    )
    assert not _smart_router_band_hidden(tui)
    # The hint row and the toggle's reply name the state but are not the band.
    tui.screen.display = [
        f"  ug-smart-router: Smart Router is {state.lower()}",
        f"  ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents · smart router {state}",
    ]
    assert _smart_router_band_hidden(tui)


def records(agent, task, model):
    if agent == CLAUDE:
        return [
            {"type": "user", "sessionId": "session", "message": {"content": task.prompt}},
            {
                "type": "assistant",
                "sessionId": "session",
                "message": {
                    "id": "response",
                    "model": model,
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": task.value}],
                },
            },
        ]
    elif agent == CODEX:
        return [
            {"type": "session_meta", "payload": {"id": "session", "source": "cli"}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "turn"}},
            {"type": "turn_context", "payload": {"turn_id": "turn", "model": model}},
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": task.prompt}],
                },
            },
            {
                "type": "event_msg",
                "payload": {
                    "type": "task_complete",
                    "turn_id": "turn",
                    "last_agent_message": task.value,
                },
            },
        ]
    else:
        raise ValueError(f"Unsupported agent: {agent!r}")


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.mark.parametrize("agent", ["", "claud", "unsupported"])
def test_cuj_evidence_rejects_unknown_agents(tmp_path, agent):
    task = SimpleNamespace(prompt="prompt", value="answer")
    with pytest.raises(ValueError, match="Unsupported agent"):
        records(agent, task, "model")
    with pytest.raises(ValueError, match="Unsupported agent"):
        completed_turn(agent, [], task)
    with pytest.raises(ValueError, match="Unsupported agent"):
        SessionEvidence(tmp_path, agent)
    with pytest.raises(ValueError, match="Unsupported agent"):
        get_cuj_helper(agent)


@pytest.mark.parametrize("agent, helper", [(CLAUDE, ClaudeCujHelper), (CODEX, CodexCujHelper)])
def test_cuj_evidence_dispatches_to_agent_helper(tmp_path, agent, helper):
    task = SimpleNamespace(prompt="prompt", value="answer")
    native = records(agent, task, "model")
    assert issubclass(helper, BaseCujHelper)
    assert get_cuj_helper(agent) is helper
    assert completed_turn(agent, native, task) == helper._completed_turn(native, task)
    boundary = SessionEvidence(tmp_path, agent)
    assert boundary.helper is helper
    assert boundary.directory == tmp_path / helper.session_directory


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
def test_cuj_evidence_completed_native_turn(tmp_path, agent):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    model = {CLAUDE: "system.ai.claude-opus-4-8", CODEX: "system.ai.gpt-6-luna"}[agent]
    boundary = SessionEvidence(tmp_path, agent)
    write_rows(boundary.directory / "new.jsonl", records(agent, task, model))
    assert task.value not in task.prompt
    result = boundary.assert_applied(task, {model}, expected=model)
    assert result["selected_model"] == model


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
@pytest.mark.parametrize("answer", ["Hello!", "", " \n "])
def test_cuj_inference_requires_nonempty_final_answer(agent, answer):
    task = SimpleNamespace(prompt="Reply with a short greeting. Request ID: unique-id.", value=None)
    rows = records(agent, SimpleNamespace(prompt=task.prompt, value=answer), "model")
    turn = completed_turn(agent, rows, task)
    if answer.strip():
        assert turn is not None
        assert turn.answer == answer
    else:
        assert turn is None


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
def test_cuj_file_task_still_requires_hidden_value(tmp_path, agent):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    rows = records(agent, SimpleNamespace(prompt=task.prompt, value="Hello!"), "model")
    assert completed_turn(agent, rows, task) is None


def test_cuj_evidence_claude_real_user_message_ends_parent_turn():
    task = SimpleNamespace(
        prompt="Delegate reading the file to one subagent.", value="hidden-value"
    )
    prompt, answer = records(CLAUDE, task, "system.ai.claude-haiku-4-5")
    user = {
        "type": "user",
        "sessionId": "session",
        "origin": {"kind": "human"},
        "message": {"content": "A different task."},
    }
    assert completed_turn(CLAUDE, [prompt, user, answer], task) is None
    user["message"]["content"] = (
        f"<task-notification><result>{task.value}</result></task-notification>"
    )
    assert completed_turn(CLAUDE, [prompt, user, answer], task) is None


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
@pytest.mark.parametrize("require_value", [True, False], ids=["file", "inference"])
@pytest.mark.parametrize(
    "failure",
    [
        "unsupported",
        "no_prompt",
        "incomplete",
        "child",
    ],
)
def test_cuj_evidence_rejects_false_positives(tmp_path, agent, require_value, failure):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    model = {CLAUDE: "system.ai.claude-opus-4-8", CODEX: "system.ai.gpt-6-sol"}[agent]
    boundary = SessionEvidence(tmp_path, agent)
    rows = records(agent, task, model)
    if not require_value:
        task.value = None
    if failure == "no_prompt":
        rows = [
            row
            for row in rows
            if row.get("type") != "user"
            and row.get("payload", {}).get("type") not in {"user_message", "message"}
        ]
    if failure == "incomplete":
        rows.pop()
    if failure == "child":
        if agent == CLAUDE:
            rows[0]["isSidechain"] = True
        elif agent == CODEX:
            rows[0]["payload"]["source"] = {"subagent": "parent"}
        else:
            raise ValueError(f"Unsupported agent: {agent!r}")
    write_rows(boundary.directory / "new.jsonl", rows)
    with pytest.raises(AssertionError):
        boundary.assert_applied(
            task,
            {"system.ai.other"} if failure == "unsupported" else {model},
            expected=model,
        )


@pytest.mark.parametrize("require_value", [True, False], ids=["file", "inference"])
def test_cuj_evidence_codex_rejects_wrong_turn(tmp_path, require_value):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    rows = records(CODEX, task, "gpt-6-sol")
    if not require_value:
        task.value = None
    wrong_turn = copy.deepcopy(rows)
    wrong_turn[-1]["payload"]["turn_id"] = "different-turn"
    assert completed_turn(CODEX, wrong_turn, task) is None


def _tagged_codex_notification(row):
    notification = copy.deepcopy(row)
    notification["payload"]["content"] = [{"type": "input_text", "text": "<subagent_notification>"}]
    notification["internal_chat_message_metadata_passthrough"] = {
        "content_item_kinds": ["multi_agent.subagent_notification"]
    }
    return notification


def _codex_parent_delegation_records(task, model):
    rows = records(CODEX, SimpleNamespace(prompt="initial", value="initial"), model)
    target = records(CODEX, task, model)[1:]
    for row in target:
        if row["type"] != "response_item":
            row["payload"]["turn_id"] = "delegate"
    rows.extend(
        [
            {"type": "event_msg", "payload": {"type": "user_message", "message": task.prompt}},
            *target[:3],
            _tagged_codex_notification(target[2]),
            target[3],
        ]
    )
    return rows


def test_cuj_evidence_codex_delegated_parent_turn(tmp_path):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    task.prompt = task.delegate_prompt
    rows = _codex_parent_delegation_records(task, "gpt-6-sol")
    later = records(CODEX, SimpleNamespace(prompt="later", value="later"), "gpt-6-sol")[1:]
    for row in later:
        if row["type"] != "response_item":
            row["payload"]["turn_id"] = "later"
    rows.extend(later)
    turn = completed_turn(CODEX, rows, task)
    assert turn is not None
    assert (turn.turn_id, turn.answer) == ("delegate", task.value)


@pytest.mark.parametrize("case", ["aborted", "later", "notification", "duplicate"])
def test_cuj_evidence_codex_rejects_follow_up_false_positives(tmp_path, case):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    rows = records(CODEX, task, "gpt-6-sol")
    if case == "aborted":
        rows[-1]["payload"]["type"] = "turn_aborted"
    elif case == "later":
        rows.pop()
        rows.append({"type": "event_msg", "payload": {"type": "task_started", "turn_id": "later"}})
    elif case == "notification":
        rows[3] = _tagged_codex_notification(rows[3])
    else:
        rows.insert(-1, copy.deepcopy(rows[3]))
    if case == "duplicate":
        with pytest.raises(AssertionError, match="Prompt was submitted more than once"):
            completed_turn(CODEX, rows, task)
    else:
        assert completed_turn(CODEX, rows, task) is None


def _inference_request(agent, sequence, prompt, tools):
    field = "messages" if agent == CLAUDE else "input"
    content = prompt if agent == CLAUDE else [{"type": "input_text", "text": prompt}]
    return SimpleNamespace(
        method="POST",
        path=INFERENCE_PATHS[agent],
        sequence=sequence,
        payload={field: [{"role": "user", "content": content}], "tools": tools},
    )


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
@pytest.mark.parametrize(
    ("method", "path", "sequence"),
    [("GET", None, 2), ("POST", "/models", 2), ("POST", None, 1)],
)
def test_cuj_task_inference_skips_unrelated_empty_bodies(agent, method, path, sequence):
    unrelated = RecordedRequest(sequence, method, path or INFERENCE_PATHS[agent], {}, b"")
    task = _inference_request(agent, 3, "task prompt", [{"name": "Read"}])
    assert task_inference_request([unrelated, task], agent, "task prompt", after=1) is task


def test_cuj_task_inference_selection_uses_exact_tool_prompt():
    prompt = "Read input-file.txt using a tool. Reply with only its contents."
    claude = [
        _inference_request(CLAUDE, 1, f"Name this session: {prompt}", []),
        _inference_request(CLAUDE, 2, prompt, []),
        _inference_request(CLAUDE, 3, prompt, [{"name": "Read"}]),
    ]
    assert task_inference_request(claude, CLAUDE, prompt) is claude[2]
    child_prompt = "Read input-file.txt using a tool and return its contents."
    parent = _inference_request(
        CODEX, 4, "Delegate this task to one subagent.", [{"name": "spawn_agent"}]
    )
    child = _inference_request(CODEX, 5, child_prompt, [{"name": "read_file"}])
    assert task_inference_request([parent, child], CODEX, child_prompt, after=3) is child
    with pytest.raises(AssertionError, match="No tool-capable"):
        task_inference_request([parent, child], CODEX, child_prompt, after=5)


@pytest.mark.parametrize("lite", [False, True], ids=["codex-0.154.0", "codex-0.162.1"])
def test_cuj_codex_task_inference_accepts_both_tool_formats(lite):
    prompt = "Read input-file.txt using a tool. Reply with only its contents."
    request = _inference_request(CODEX, 2, prompt, [{"type": "function", "name": "read_file"}])
    tool_holder = request.payload
    if lite:
        tool_holder = {
            "type": "additional_tools",
            "role": "developer",
            "tools": request.payload.pop("tools"),
        }
        request.payload["input"].insert(0, tool_holder)

    assert task_inference_request([request], CODEX, prompt, after=1) is request
    with pytest.raises(AssertionError, match="No tool-capable"):
        task_inference_request([request], CODEX, prompt + " Different task.")
    with pytest.raises(AssertionError, match="No tool-capable"):
        task_inference_request([request], CODEX, prompt, after=2)
    for invalid_tools in ([], {}, None):
        tool_holder["tools"] = invalid_tools
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, prompt)


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
@pytest.mark.parametrize("after", [0, 1])
@pytest.mark.parametrize("suffix", ["\n", "\n\n", " ", "\nDifferent task."])
def test_cuj_task_inference_only_allows_claude_child_transport_newline(agent, after, suffix):
    prompt = "Read input-file.txt using a tool and return its contents."
    request = _inference_request(agent, 2, prompt + suffix, [{"name": "Read"}])
    if agent == CLAUDE and after and suffix == "\n":
        assert task_inference_request([request], agent, prompt, after=after) is request
    else:
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], agent, prompt, after=after)


@pytest.mark.parametrize("suffix", ["", "__sr_on"])
def test_cuj_codex_encrypted_child_inference_matches_routed_task_name(suffix):
    request = _inference_request(CODEX, 3, "parent prompt", [{"name": "exec"}])
    message = {
        "type": "agent_message",
        "author": "/root",
        "recipient": "/root/read_file" + suffix,
        "content": [{"type": "encrypted_content", "encrypted_content": "gAAAAAopaque"}],
    }
    request.payload["input"].append(message)
    assert task_inference_request([request], CODEX, "read_file", after=2) is request
    for prompt, after in (("another_task", 2), ("read_file", 0), ("read_file", 3)):
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, prompt, after=after)
    for change in (
        {"type": "message", "role": "user"},
        {"recipient": "/root/another_task"},
        {"recipient": "/root/read_file__sr_off"},
        {"recipient": "/root/read_file_other"},
        {"content": [{"type": "input_text", "text": "read_file"}]},
        {"content": [{"type": "encrypted_content", "encrypted_content": ""}]},
    ):
        original = message.copy()
        message.update(change)
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, "read_file", after=2)
        message.clear()
        message.update(original)
    request.payload["tools"] = []
    with pytest.raises(AssertionError, match="No tool-capable"):
        task_inference_request([request], CODEX, "read_file", after=2)


@pytest.mark.parametrize("lite", [False, True], ids=["top-level-tools", "responses-lite"])
def test_cuj_codex_plaintext_child_inference_matches_routed_task(lite):
    prompt = "Read input-file.txt using a tool.\nReturn only its contents. Do not delegate."
    request = _inference_request(CODEX, 3, "parent prompt", [{"name": "exec"}])
    tool_holder = request.payload
    if lite:
        tool_holder = {
            "type": "additional_tools",
            "role": "developer",
            "tools": request.payload.pop("tools"),
        }
        request.payload["input"].insert(0, tool_holder)
    assignment = (
        "Message Type: NEW_TASK\nTask name: /root/read_file\nSender: /root\nPayload:\n" + prompt
    )
    message = {
        "type": "agent_message",
        "author": "/root",
        "recipient": "/root/read_file",
        "content": [{"type": "input_text", "text": assignment}],
    }
    request.payload["input"].append(message)

    assert task_inference_request([request], CODEX, prompt, after=2) is request
    for expected, after in (
        ("read_file", 2),
        (prompt + " Different task.", 2),
        (prompt, 0),
        (prompt, 3),
    ):
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, expected, after=after)
    for change in (
        {"type": "message", "role": "user"},
        {"author": "/root/another_parent"},
        {"author": None},
        {"recipient": "/root/another_task"},
        {"recipient": None},
        {"content": [{"type": "input_text", "text": prompt}]},
        {"content": [{"type": "input_text", "text": assignment + "\n"}]},
        {"content": [{"type": "input_text", "text": assignment.replace("NEW_TASK", "MESSAGE")}]},
    ):
        original = message.copy()
        message.update(change)
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, prompt, after=2)
        message.clear()
        message.update(original)
    for invalid_tools in ([], {}, None):
        tool_holder["tools"] = invalid_tools
        with pytest.raises(AssertionError, match="No tool-capable"):
            task_inference_request([request], CODEX, prompt, after=2)


def test_cuj_evidence_ignores_existing_session(tmp_path):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    first = SessionEvidence(tmp_path, CLAUDE)
    write_rows(first.directory / "old.jsonl", records(CLAUDE, task, "system.ai.claude-opus-4-8"))
    boundary = SessionEvidence(tmp_path, CLAUDE)
    assert boundary.completed(task) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("anthropic-aigw-1234abcd-system.ai.glm-5-2[1m]", "system.ai.glm-5-2"),
        ("gpt-5.6-sol", "system.ai.gpt-5-6-sol"),
        ("system.ai.gpt-6-sol", "system.ai.gpt-6-sol"),
        (
            "anthropic-aigw-invalid-claude-opus-4-8",
            "system.ai.anthropic-aigw-invalid-claude-opus-4-8",
        ),
    ],
)
def test_cuj_evidence_only_normalizes_known_aliases(raw, expected):
    assert canonical_model(raw) == expected


def test_cuj_evidence_shared_jsonl_reader_handles_partial_and_complete_final_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text('{"a": 1}\n{"partial":')
    assert read_jsonl(path) == [{"a": 1}]
    path.write_text('{"a": 1}\n{"b": 2}')
    assert read_jsonl(path) == [{"a": 1}, {"b": 2}]
    path.write_text("not json\n")
    with pytest.raises(json.JSONDecodeError):
        read_jsonl(path)


def test_cuj_evidence_shared_jsonl_reader_decodes_utf8_regardless_of_locale(tmp_path):
    # Agent transcripts are UTF-8; Windows' cp1252 default cannot decode `”` (ends in 0x9d).
    path = tmp_path / "events.jsonl"
    path.write_bytes('{"text": "the value is “42” — done"}\n'.encode())
    assert read_jsonl(path) == [{"text": "the value is “42” — done"}]


def test_cuj_uses_shared_file_task_without_exposing_answer(tmp_path):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    task.prompt += " Do not delegate."
    assert (tmp_path / task.filename).read_text().strip() == task.value
    assert task.value not in task.prompt
    assert "Do not delegate." in task.prompt


@pytest.mark.parametrize("answer", ["complete", "truncated", "tool-only"])
def test_copilot_file_task_requires_complete_hidden_answer(tmp_path, answer):
    task = FileTask(SimpleNamespace(cwd=tmp_path))
    assert len(task.value) == 6
    content = task.value[:-1] if answer == "truncated" else task.value
    message = (
        {"type": "tool.execution_complete", "data": {"result": {"content": content}}}
        if answer == "tool-only"
        else {"type": "assistant.message", "data": {"content": content}}
    )
    result = SimpleNamespace(
        returncode=0,
        stdout="\n".join(json.dumps(row) for row in [message, {"type": "assistant.turn_end"}]),
    )
    if answer == "complete":
        task.assert_headless_answer("copilot", result)
    else:
        with pytest.raises(AssertionError):
            task.assert_headless_answer("copilot", result)


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
@pytest.mark.parametrize("failure", [None, "role", "prompt", "model", "schema", "status", "body"])
def test_cuj_inference_evidence_requires_exact_task_model_schema_and_response(agent, failure):
    task = SimpleNamespace(prompt="Read the fixture and return its contents")
    model = f"ug_e2e.models.{'claude_haiku' if agent == CLAUDE else 'gpt_luna'}"
    field = "messages" if agent == CLAUDE else "input"
    content_type = "text" if agent == CLAUDE else "input_text"
    payload = {
        "model": "wrong-model" if failure == "model" else model,
        field: [
            {
                "role": "assistant" if failure == "role" else "user",
                "content": [
                    {
                        "type": content_type,
                        "text": f"Quoted: {task.prompt}" if failure == "prompt" else task.prompt,
                    }
                ],
            }
        ],
    }
    request = RecordedRequest(
        sequence=1,
        method="POST",
        path=INFERENCE_PATHS[agent],
        headers={
            MODEL_SERVICE_PARENT_SCHEMA_HEADER.lower(): (
                "ug_e2e.other_models" if failure == "schema" else "ug_e2e.models"
            )
        },
        body=json.dumps(payload).encode(),
    )
    response = RecordedResponse(
        status_code=403 if failure == "status" else 200,
        headers={},
        body=b"" if failure == "body" else b"model response",
    )
    recorder = SimpleNamespace(
        requests_after=lambda checkpoint: (request,),
        response_for=lambda matched, timeout: response,
    )
    if failure is None:
        assert_inference_evidence(recorder, 0, agent, task, model, parent_schema="ug_e2e.models")
    else:
        with pytest.raises(AssertionError):
            assert_inference_evidence(
                recorder, 0, agent, task, model, parent_schema="ug_e2e.models"
            )


@pytest.mark.parametrize("failure", [None, "model", "tokens", "error", "side_model"])
def test_cuj_claude_headless_model_requires_expected_model_output_tokens(failure):
    model = "ug_e2e.models.claude_haiku"
    usage = {
        "wrong-model" if failure == "model" else model: {
            "outputTokens": 0 if failure == "tokens" else 1
        }
    }
    if failure == "side_model":
        usage["ug_e2e.models.claude_sonnet"] = {"outputTokens": 1}
    result = SimpleNamespace(
        stdout=json.dumps(
            {
                "type": "result",
                "is_error": failure == "error",
                "modelUsage": usage,
            }
        )
    )
    if failure is None:
        assert_claude_headless_model(result, model)
    else:
        with pytest.raises(AssertionError):
            assert_claude_headless_model(result, model)


@pytest.mark.parametrize("enabled", [True, False])
def test_cuj4_hint_row_requires_the_current_state(enabled):
    state, other = ("ON", "OFF") if enabled else ("OFF", "ON")
    row = f"  ⏵⏵ auto mode on (shift+tab to cycle) · PR #1138 · ← for agents · smart router {state}"
    tui = SimpleNamespace(screen=SimpleNamespace(display=[row]))
    assert _smart_router_hint_shown(tui, enabled=enabled)
    assert not _smart_router_hint_shown(tui, enabled=not enabled)
    # A row holding only the state, as when no other hint shows, still counts.
    tui.screen.display = [f"  smart router {state}  "]
    assert _smart_router_hint_shown(tui, enabled=enabled)
    # The band and the toggle reply name the state but are not the hint row.
    tui.screen.display = [
        f"unity gateway smart router  {state}  — routing subagents    [-]",
        f"  ug-smart-router: Smart Router is {state.lower()}",
        f"  ⏵⏵ auto mode on (shift+tab to cycle) · smart router {other}",
    ]
    assert not _smart_router_hint_shown(tui, enabled=enabled)


@pytest.mark.parametrize("agent", [CLAUDE, CODEX])
def test_cuj4_logs_requires_populated_current_output_and_observed_model(agent):
    command = "/smart-router logs" if agent == CLAUDE else "$smart-router logs"
    output = (
        "Smart Router logs\n1 routed prompt this session\n"
        "just now  Search the repository  claude-sonnet-5\n"
        if agent == CLAUDE
        else "1 routed subagents this session (showing last 1)\n"
        "ID WHEN TASK MODEL ROUTING\n"
        "0123abcd just now Search the repository claude-sonnet-5 123 ms\n"
    )
    models = {"system.ai.claude-sonnet-5"}
    assert _smart_router_logs_shown(output, agent=agent, models=models)
    assert _smart_router_logs_shown(
        command + "\n" + output, agent=agent, models=models, command=command
    )
    for screen in (
        command,
        output + "\n" + command,
        "Smart Router logs\nID WHEN TASK MODEL ROUTING",
        output.replace("1 routed", "0 routed"),
        output.replace("claude-sonnet-5", "unobserved-model"),
    ):
        assert not _smart_router_logs_shown(screen, agent=agent, models=models, command=command)
    for incomplete in (
        output.replace("claude-sonnet-5", "unobserved-model"),
        output.replace("1 routed", "0 routed"),
        "Smart Router logs\n1 routed prompt this session\nclaude-sonnet-5",
        "1 routed subagents this session\nID WHEN TASK MODEL ROUTING\nclaude-sonnet-5",
    ):
        assert not _smart_router_logs_shown(incomplete, agent=agent, models=models)


_USAGE_COMMAND_OUTPUT = """Smart Router savings
Estimated savings: $4.00 (80%)
Actual estimated cost: $1.00
Baseline estimated cost: $5.00
Requests (completed responses; newest last)
WHEN MODEL BASELINE WOULD COST ACTUAL SAVED
2m ago claude-sonnet-5 claude-opus-4-8 $5.00 $1.00 $4.00
When = response completed, as in routing logs; — = unavailable.
"""


@pytest.mark.parametrize("command", ["/smart-router usage", "$smart-router usage"])
def test_cuj4_usage_requires_current_numeric_summary_and_correlated_request_rows(command):
    models = {"system.ai.claude-sonnet-5"}
    assert _smart_router_usage_shown(_USAGE_COMMAND_OUTPUT, models=models)
    assert _smart_router_usage_shown(
        command + "\n" + _USAGE_COMMAND_OUTPUT, models=models, command=command
    )
    wrapped = _USAGE_COMMAND_OUTPUT.replace("sonnet-5", "sonn\n  et-5").replace(
        "$5.00", "$5.\n  00"
    )
    assert _smart_router_usage_shown(command + "\n" + wrapped, models=models, command=command)
    for screen in (
        command,
        _USAGE_COMMAND_OUTPUT + "\n" + command,
        "Smart Router savings\nWHEN MODEL BASELINE WOULD COST ACTUAL SAVED",
    ):
        assert not _smart_router_usage_shown(screen, models=models, command=command)


@pytest.mark.parametrize(
    "output",
    [
        _USAGE_COMMAND_OUTPUT.replace(
            "2m ago claude-sonnet-5 claude-opus-4-8 $5.00 $1.00 $4.00", ""
        ),
        _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "— — —"),
        _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "$5.00 $1.00 $9.00"),
        _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "$5.00 -$1.00 $6.00"),
        _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "$5.00 $1.00 $NaN"),
        _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "$5.00 $1.00 $1,,4.00"),
        _USAGE_COMMAND_OUTPUT.replace("claude-sonnet-5", "unobserved-model"),
        _USAGE_COMMAND_OUTPUT.replace(
            "claude-sonnet-5 claude-opus-4-8", "unobserved-model claude-sonnet-5"
        ),
        _USAGE_COMMAND_OUTPUT.replace(
            "Estimated savings: $4.00 (80%)", "Savings unavailable: incomplete usage"
        ),
        _USAGE_COMMAND_OUTPUT.replace("Actual estimated cost: $1.00", "Actual estimated cost: —"),
        _USAGE_COMMAND_OUTPUT.replace(
            "$5.00 $1.00 $4.00", "$5.00 $1.00 $4.00\njust now model baseline — — —"
        ),
    ],
)
def test_cuj4_usage_rejects_missing_unavailable_or_malformed_costs(output):
    assert not _smart_router_usage_shown(output, models={"system.ai.claude-sonnet-5"})


def test_cuj4_usage_accepts_zero_and_negative_savings_without_fixed_request_counts():
    for actual, saved, summary in (
        ("5.00", "0.00", "Estimated savings: $0.00 (0%)"),
        ("6.00", "-1.00", "Estimated cost increase: $1.00 (20%)"),
    ):
        output = _USAGE_COMMAND_OUTPUT.replace("Estimated savings: $4.00 (80%)", summary)
        output = output.replace("Actual estimated cost: $1.00", f"Actual estimated cost: ${actual}")
        output = output.replace(
            "$5.00 $1.00 $4.00",
            f"$5.00 ${actual} " + (f"-${saved[1:]}" if saved.startswith("-") else f"${saved}"),
        )
        assert _smart_router_usage_shown(output, models={"system.ai.claude-sonnet-5"})


def test_cuj4_usage_correlates_native_aliases_and_dotted_codex_models():
    for native, routed in (
        ("anthropic-aigw-1234abcd-system.ai.claude-sonnet-5[1m]", "system.ai.claude-sonnet-5"),
        ("gpt-6.1-sol", "system.ai.gpt-6-1-sol"),
    ):
        output = _USAGE_COMMAND_OUTPUT.replace("claude-sonnet-5", native)
        assert _smart_router_usage_shown(output, models={routed})


@pytest.mark.parametrize("command", ["$smart-router logs", "$smart-router usage"])
def test_cuj_codex_selected_skill_context_preserves_its_completed_turn(command):
    report = (
        _USAGE_COMMAND_OUTPUT
        if command.endswith("usage")
        else "1 routed subagents this session (showing last 1)\n"
        "│ ID WHEN TASK MODEL ROUTING │\n"
        "│ 6e8bb059 just now Read-only assignment claude-sonnet-5 1838 ms │"
    )
    task = SimpleNamespace(prompt=command, value=report)
    rows = records(CODEX, task, "gpt-6.1-sol")
    task.value = None
    rows[3]["metadata"] = {"client_authored": True}
    rows[3]["payload"]["internal_chat_message_metadata_passthrough"] = {
        "turn_id": "turn",
        "content_item_kinds": ["text"],
    }
    context = {
        "type": "response_item",
        "metadata": {"history_sequence": 26, "client_authored": False},
        "payload": {
            "type": "message",
            "role": "user",
            "content": [
                {
                    "type": "input_text",
                    "text": "<skill>\n<name>smart-router</name>\n<path>/isolated/.codex/skills/smart-router/SKILL.md</path>\nReport local usage.\n</skill>",
                }
            ],
            "internal_chat_message_metadata_passthrough": {
                "turn_id": "turn",
                "content_item_kinds": ["skills.selected_skill_instructions"],
                "content_item_metadata": [{"provenance": {"type": "skills"}}],
            },
        },
    }
    rows.insert(4, context)
    turn = completed_turn(CODEX, rows, task)
    assert turn is not None
    assert (turn.session_id, turn.turn_id, turn.answer) == ("session", "turn", report)
    if command.endswith("usage"):
        assert _smart_router_usage_shown(turn.answer, models={"system.ai.claude-sonnet-5"})
    else:
        assert _smart_router_logs_shown(
            turn.answer, agent=CODEX, models={"system.ai.claude-sonnet-5"}
        )
    # A real subsequent user prompt still separates the completion from this command.
    rows.insert(
        -1,
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "a different user request"}],
            },
        },
    )
    assert completed_turn(CODEX, rows, task) is None


@pytest.mark.parametrize(
    "case", ["client_authored", "wrong_turn", "wrong_kind", "mixed_kind", "plain_text", "event"]
)
def test_cuj_codex_does_not_ignore_arbitrary_followups_as_skill_context(case):
    task = SimpleNamespace(prompt="$smart-router logs", value="report")
    rows = records(CODEX, task, "gpt-6-sol")
    context = {
        "type": "response_item",
        "metadata": {"client_authored": False},
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "<skill>instructions</skill>"}],
            "internal_chat_message_metadata_passthrough": {
                "turn_id": "turn",
                "content_item_kinds": ["skills.selected_skill_instructions"],
            },
        },
    }
    if case == "client_authored":
        context["metadata"]["client_authored"] = True
    elif case == "wrong_turn":
        context["payload"]["internal_chat_message_metadata_passthrough"]["turn_id"] = "later"
    elif case == "wrong_kind":
        context["payload"]["internal_chat_message_metadata_passthrough"]["content_item_kinds"] = [
            "text"
        ]
    elif case == "mixed_kind":
        context["payload"]["internal_chat_message_metadata_passthrough"][
            "content_item_kinds"
        ].append("text")
    elif case == "plain_text":
        context["payload"]["content"][0]["text"] = "ordinary followup"
    elif case == "event":
        context.update(
            type="event_msg",
            payload={"type": "user_message", "message": "<skill>instructions</skill>"},
        )
    rows.insert(4, context)
    assert completed_turn(CODEX, rows, task) is None


def test_cuj4_usage_preserves_multiple_numeric_age_rows():
    row = "2m ago claude-sonnet-5 claude-opus-4-8 $5.00 $1.00 $4.00"
    output = _USAGE_COMMAND_OUTPUT.replace(row, row + "\n" + row.replace("2m ago", "3m ago"))
    assert _smart_router_usage_shown(output, models={"system.ai.claude-sonnet-5"})


@pytest.mark.parametrize(
    "row",
    [
        "2m ago claude-sonnet-5 $5.00 $1.00 $4.00",
        "2m ago claude-sonnet-5-unobserved claude-opus-4-8 $5.00 $1.00 $4.00",
    ],
)
def test_cuj4_usage_requires_baseline_and_exact_selected_model(row):
    output = _USAGE_COMMAND_OUTPUT.replace(
        "2m ago claude-sonnet-5 claude-opus-4-8 $5.00 $1.00 $4.00", row
    )
    assert not _smart_router_usage_shown(output, models={"system.ai.claude-sonnet-5"})


def test_cuj4_usage_accepts_a_negative_submicro_cost_difference():
    output = _USAGE_COMMAND_OUTPUT.replace("$5.00 $1.00 $4.00", "$0.000001 $0.000001 -<$0.000001")
    assert _smart_router_usage_shown(output, models={"system.ai.claude-sonnet-5"})


def test_cuj4_codex_logs_footer_does_not_shadow_the_current_prompt():
    command = "$smart-router logs"
    report = (
        "1 routed subagents this session (showing last 1)\n"
        "│ ID WHEN TASK MODEL ROUTING │\n"
        "│ 127b03eb just now Read-only task gpt-6-luna 2002 ms │\n"
        "Show one: $smart-router logs --id <ID>"
    )
    screen = f"› {command}\n• Ran logs\n{report}\n• {report}\n› Ask Codex to do anything"
    assert _smart_router_logs_shown(
        screen, agent=CODEX, models={"system.ai.gpt-6-luna"}, command=command
    )
    assert not _smart_router_logs_shown(
        report, agent=CODEX, models={"system.ai.gpt-6-luna"}, command=command
    )
    assert not _smart_router_logs_shown(
        screen + f"\n› {command}", agent=CODEX, models={"system.ai.gpt-6-luna"}, command=command
    )


@pytest.mark.parametrize(
    "prompt", ["/smart-router usage", "❯ /smart-router usage", "› $smart-router usage"]
)
def test_cuj4_usage_accepts_native_or_plain_command_lines(prompt):
    command = "$smart-router usage" if "$" in prompt else "/smart-router usage"
    assert _smart_router_usage_shown(
        prompt + "\n" + _USAGE_COMMAND_OUTPUT, models={"system.ai.claude-sonnet-5"}, command=command
    )
