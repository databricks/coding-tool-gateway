"""Native metadata attribution at main-turn and subagent-spawn boundaries."""

import asyncio
import copy
import json
from contextlib import asynccontextmanager

import pytest

from ucode.constants import SMART_ROUTING_ENV_KEYS
from ucode.smart_routing import codex_interposer, session_env, session_log
from ucode.smart_routing.codex_auto import AUTO_MODEL
from ucode.smart_routing.codex_metadata import (
    ROUTING_STATE_KEY,
    RoutingMetadata,
    stamp_spawn,
)


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("name", ["reviewer", "reviewer__sr_on", "reviewer__sr_on__sr_off"])
def test_spawn_stamp_preserves_routed_model_and_opaque_input(enabled, name):
    payload = {
        "tool_input": {"task_name": name, "message": {"encrypted": "opaque"}, "fork_turns": "all"}
    }
    output = {
        "systemMessage": "routing notice",
        "hookSpecificOutput": {"updatedInput": {"model": "gpt-6-sol"}},
    }
    before = copy.deepcopy((payload, output))
    stamped = stamp_spawn(payload, enabled, output)
    assert stamped["systemMessage"] == "routing notice"
    hook = stamped["hookSpecificOutput"]
    assert hook["permissionDecision"] == "allow"
    assert hook["updatedInput"] == {
        "task_name": f"reviewer__sr_{'on' if enabled else 'off'}",
        "message": {"encrypted": "opaque"},
        "fork_turns": "all",
        "model": "gpt-6-sol",
    }
    assert (payload, output) == before


class Wire:
    def __init__(self):
        self.messages = []

    async def send(self, raw):
        message = json.loads(raw)
        self.messages.append(message)


def controller(tmp_path):
    controls = tmp_path / "controls.json"
    controls.write_text("{}")
    tui = Wire()
    metadata = RoutingMetadata(controls, lambda _: None)
    return metadata, tui, controls


@pytest.mark.parametrize(
    ("validation", "logged"),
    [
        (
            {
                "routing_disabled": True,
                "router_name": "stable",
                "available_route_options": [{"model": "gpt-5", "harness": "codex"}],
            },
            1,
        ),
        ({"routing_disabled": False}, 0),
        ({"routing_disabled": True, "router_name": "stable", "logged": True}, 0),
    ],
    ids=["unsupported", "supported", "toggle-already-logged"],
)
def test_route_validation_is_logged_once_for_the_root_thread(tmp_path, validation, logged):
    async def run():
        metadata, _, _ = controller(tmp_path)
        turn = {"id": "input", "method": "turn/start", "params": {"threadId": "root"}}
        # The first prompt can precede the startup check's result file.
        await asyncio.wait_for(metadata.before_tui(copy.deepcopy(turn)), 2)
        session_env.validation_result_path(metadata.controls).write_text(json.dumps(validation))
        for _ in range(2):
            await asyncio.wait_for(metadata.before_tui(copy.deepcopy(turn)), 2)

    asyncio.run(run())
    records = session_log.read_records("codex", "root", session_log.ROUTE_VALIDATION_TYPE)
    assert [(r["harness"], r["session_id"], r["router_name"]) for r in records] == (
        [("codex", "root", "stable")] if logged else []
    )


class StreamingWire(Wire):
    def __init__(self):
        super().__init__()
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.read_finished = asyncio.Event()
        self.closed = False

    async def send(self, raw):
        await super().send(raw)
        self.outgoing.put_nowait(json.loads(raw))

    async def __aiter__(self):
        try:
            while (message := await self.incoming.get()) is not None:
                yield json.dumps(message)
        finally:
            self.read_finished.set()


@pytest.fixture
def running_interposer(tmp_path, monkeypatch):
    @asynccontextmanager
    async def run(
        *,
        controls_text="{}",
        log=lambda _: None,
        auto_picker=False,
        validate_model_list=None,
        savings=False,
        startup_verdict=None,
    ):
        controls = tmp_path / "controls.json"
        if controls_text is not None:
            controls.write_text(controls_text)
        if savings:
            codex_interposer.codex_savings.config_path(controls).write_text(
                json.dumps(
                    {
                        "usage_directory": str(tmp_path / "usage"),
                        "price_cache": str(tmp_path / "prices.json"),
                        "first_prompt": False,
                    }
                )
            )
        upstream, tui = StreamingWire(), StreamingWire()

        @asynccontextmanager
        async def connect(*args, **kwargs):
            try:
                yield upstream
            finally:
                upstream.closed = True

        monkeypatch.setattr(codex_interposer, "connect", connect)
        task = asyncio.create_task(
            codex_interposer._handle_tui(
                tui,
                "ws://localhost",
                None,
                log,
                session_controls=controls,
                auto_picker=auto_picker,
                validate_model_list=validate_model_list,
                startup_verdict=startup_verdict,
            )
        )
        try:
            for thread in ({"id": "main"}, {"id": "child", "parentThreadId": "main"}):
                message = {"result": {"thread": thread}}
                upstream.incoming.put_nowait(message)
                assert await asyncio.wait_for(tui.outgoing.get(), 2) == message
            yield task, upstream, tui, controls
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return run


@pytest.mark.parametrize("existing_patch", [None, {"other": "kept"}])
def test_turn_metadata_preserves_other_fields_and_does_not_modify_child_input(
    tmp_path, existing_patch
):
    async def run():
        metadata, _, controls = controller(tmp_path)
        metadata.children.add("child")
        for enabled in (True, False, True):
            controls.write_text(
                json.dumps({} if enabled else dict.fromkeys(SMART_ROUTING_ENV_KEYS, "0"))
            )
            message = {
                "id": "start",
                "method": "turn/start",
                "params": {
                    "threadId": "main",
                    "input": [{"type": "text", "text": "work"}],
                    "model": "chosen",
                    "responsesapiClientMetadata": {"caller": "kept"},
                    "responsesapiClientMetadataPatch": existing_patch,
                },
            }
            forwarded = await metadata.before_tui(copy.deepcopy(message))
            expected = copy.deepcopy(message)
            expected["params"]["responsesapiClientMetadataPatch"] = {
                **(existing_patch or {}),
                ROUTING_STATE_KEY: "on" if enabled else "off",
            }
            assert forwarded == expected
            child = {
                "id": "child-start",
                "method": "turn/start",
                "params": {"threadId": "child", "input": []},
            }
            assert await metadata.before_tui(copy.deepcopy(child)) == child

    asyncio.run(run())


def test_child_navigation_does_not_change_child_attribution(tmp_path):
    metadata, _, _ = controller(tmp_path)
    metadata.observe({"id": 1, "result": {"thread": {"id": "main", "source": "cli"}}})
    metadata.observe(
        {
            "id": 2,
            "result": {
                "thread": {
                    "id": "child",
                    "source": {"subAgent": {"thread_spawn": {"parent_thread_id": "main"}}},
                }
            },
        }
    )
    assert metadata.children == {"child"}


LATE_UNSUPPORTED = {"routing_disabled": True, "validation_ms": 120}
LATE_FAILED = {"routing_disabled": True, "validation_failed": True, "validation_ms": 90}
PASSED = {"routing_disabled": False}
ZEROS = dict.fromkeys(SMART_ROUTING_ENV_KEYS, "0")


# Captured from the live TUI: a same-model re-pick sends the model as null, with the current model in the collaboration settings.
SAME_MODEL_PICK = {
    "method": "thread/settings/update",
    "params": {
        "threadId": "THREAD",
        "model": None,
        "effort": "low",
        "collaborationMode": {
            "mode": "default",
            "settings": {
                "model": "gpt-one",
                "reasoning_effort": "low",
                "developer_instructions": None,
            },
        },
    },
}
SAME_MODEL_BATCH = {
    "method": "config/batchWrite",
    "params": {
        "edits": [
            {"keyPath": "model", "value": "gpt-one", "mergeStrategy": "replace"},
            {"keyPath": "model_reasoning_effort", "value": "low", "mergeStrategy": "replace"},
        ]
    },
}
# Captured from the live TUI: a change of effort alone, with the model still null.
EFFORT_ONLY_UPDATE = {
    "method": "thread/settings/update",
    "params": {
        "threadId": "THREAD",
        "model": None,
        "effort": "medium",
        "collaborationMode": {
            "mode": "default",
            "settings": {
                "model": "gpt-one",
                "reasoning_effort": "medium",
                "developer_instructions": "# Collaboration Mode: Default",
            },
        },
    },
}
# A collaboration-mode change (plan) with no effort and no model.
MODE_ONLY_UPDATE = {
    "method": "thread/settings/update",
    "params": {
        "threadId": "THREAD",
        "model": None,
        "collaborationMode": {
            "mode": "plan",
            "settings": {"model": "gpt-one", "reasoning_effort": None},
        },
    },
}
STALE_AUTO_PICKS = {
    "settings_update": {
        "method": "thread/settings/update",
        "params": {"model": AUTO_MODEL, "effort": None},
    },
    "batch_write": {
        "method": "config/batchWrite",
        "params": {
            "edits": [{"keyPath": "model", "value": AUTO_MODEL, "mergeStrategy": "replace"}]
        },
    },
}
# The thread/start response shape from the generated protocol schema: no collaborationMode, and sandbox instead of sandboxPolicy.
THREAD_START_RESULT = {
    "approvalPolicy": "never",
    "approvalsReviewer": "user",
    "cwd": "/workspace",
    "modelProvider": "databricks",
    "sandbox": {"type": "workspaceWrite"},
}


UNSUPPORTED_WARNING = {"routing_disabled": True, "validation_ms": 120}


def _prompt(metadata, turn_id):
    async def send():
        await asyncio.wait_for(
            metadata.before_tui(
                {"id": turn_id, "method": "turn/start", "params": {"threadId": "root"}}
            ),
            2,
        )
        metadata.observe(
            {"method": "turn/started", "params": {"threadId": "root", "turn": {"id": turn_id}}}
        )

    asyncio.run(send())


def _complete(metadata, turn_id):
    metadata.observe(
        {"method": "turn/completed", "params": {"threadId": "root", "turn": {"id": turn_id}}}
    )


def test_warning_hides_when_the_prompt_sent_while_it_showed_completes(tmp_path):
    metadata, _, _ = controller(tmp_path)
    session_env.validation_result_path(metadata.controls).write_text(
        json.dumps(UNSUPPORTED_WARNING)
    )
    _prompt(metadata, "first")
    _complete(metadata, "first")
    assert session_env.validation_dismissed_path(metadata.controls).exists()


def test_warning_stays_through_a_turn_already_running_when_it_arrives(tmp_path):
    metadata, _, _ = controller(tmp_path)
    dismissed = session_env.validation_dismissed_path(metadata.controls)
    _prompt(metadata, "first")
    session_env.validation_result_path(metadata.controls).write_text(
        json.dumps(UNSUPPORTED_WARNING)
    )
    _complete(metadata, "first")
    assert not dismissed.exists()
    _prompt(metadata, "second")
    _complete(metadata, "second")
    assert dismissed.exists()
