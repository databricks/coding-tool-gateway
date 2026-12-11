"""The registered effort flag controls supported routed decisions."""

import io
import json

import pytest

from ucode.smart_routing import routing


@pytest.mark.parametrize(
    ("harness", "enabled", "expected"),
    [("codex", "0", None), ("codex", "1", "high"), ("claude", "1", None)],
)
def test_routing_effort_follows_registered_flag(monkeypatch, harness, enabled, expected):
    monkeypatch.setenv("ENABLE_SMART_ROUTING_EFFORT", enabled)

    def respond(request, timeout):
        option = json.loads(request.data)["route_options"][0]
        body = {
            "route_selection": [{"route_option": option, "params": {"reasoning_effort": "high"}}]
        }
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(routing.urllib.request, "urlopen", respond)
    decision, error = routing.select_route(
        "https://example.com", "token", "task", [("model-a", harness)], router_name="stable"
    )
    assert error is None
    assert decision.reasoning_effort == expected
