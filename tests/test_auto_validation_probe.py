"""Component checks for the opt-in delayed-validation test branch."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from ucode.smart_routing import route_validation
from ucode.smart_routing.codex_auto import CodexAutoPicker
from ucode.smart_routing.session_env import validation_result_path


def test_delayed_unsupported_fixture(monkeypatch):
    delays = []
    monkeypatch.setenv("UG_TEST_AUTO_VALIDATION_DELAY_SECONDS", "30")
    monkeypatch.setattr(route_validation.time, "sleep", delays.append)
    verdict = route_validation.validate(
        "https://unused.invalid",
        "unused",
        [("gpt-one", "codex")],
        router_name="stable",
        available_harness="codex",
    )
    assert delays == [30]
    assert verdict["routing_disabled"] is True
    assert verdict["routing_unsupported_reason"] == "insufficient_eligible_options"
    assert not verdict.get("validation_failed")


@pytest.mark.parametrize("auto_selected", [True, False])
def test_codex_fallback_only_updates_session_model(tmp_path, auto_selected):
    async def run():
        controls = tmp_path / "env.json"
        controls.write_text("{}")
        validation_result_path(controls).write_text('{"routing_disabled":true}')
        requests, notifications = [], []

        async def send(frame):
            request = json.loads(frame)
            requests.append(request)
            await picker.observe({"id": request["id"], "result": {}})

        async def notify(frame):
            notifications.append(json.loads(frame))

        picker = CodexAutoPicker(SimpleNamespace(controls=controls), None, send, notify)
        picker.thread_id = "test-thread"
        picker.settings = {"model": "gpt-one", "effort": "medium"}
        picker.displayed_auto = auto_selected
        picker.turn_active = True
        await asyncio.wait_for(picker.watch_test_validation(), 2)
        assert [request["method"] for request in requests] == (
            ["thread/settings/update"] if auto_selected else []
        )
        if auto_selected:
            assert requests[0]["params"] == {
                "threadId": "test-thread",
                "model": "gpt-one",
                "effort": "medium",
            }
            assert notifications[1]["params"]["threadSettings"]["model"] == "gpt-one"
            assert "turn_active=True" in notifications[-1]["params"]["message"]

    asyncio.run(run())
