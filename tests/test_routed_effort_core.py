"""Routing decision effort is opt-in and limited to supported integrations."""

import io
import json

import pytest

from ucode.smart_routing import routing


@pytest.mark.parametrize(
    ("harness", "enabled", "expected"),
    [("codex", "1", "high"), ("codex", "0", None), ("claude", "1", None)],
)
def test_routing_decision_effort_respects_opt_in_and_harness(
    monkeypatch, harness, enabled, expected
):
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


@pytest.mark.parametrize(
    ("value", "expected"), [("high", "high"), ("max", "max"), ("turbo", None), (None, None)]
)
def test_router_effort_rejects_unknown_levels(value, expected):
    assert routing._router_reasoning_effort({"reasoning_effort": value}) == expected


@pytest.mark.parametrize("field", ["effort", "reasoning_effort"])
def test_explicit_spawn_effort_wins(field):
    route = routing.resolve_spawn_route(
        {"tool_name": "Agent", "tool_input": {"prompt": "task", field: "low"}},
        is_spawn_agent=lambda name: name == "Agent",
        decision_fn=lambda _task: (
            routing.RoutingDecision(model="model-a", reasoning_effort="high"),
            None,
        ),
        model_id_mapper=lambda model: model,
    )
    assert route is not None
    assert route.decision.reasoning_effort is None
    assert route.tool_input[field] == "low"
