- date: 2026-12-10
- test: `tests/test_smart_router.py::test_launches_turn_routing_off_without_requiring_a_reason`
- kind: test bug
- PR: #2289

Review found that this test enabled collection while inheriting the developer's Claude session and leaving Isaac lookup and process creation real. Supply a synthetic session, stub both collector boundaries on the shared monkeypatch undo stack, and clear the inherited handoff marker so both mocked observation stages are exercised. Keep all four launch/reason cases and the full routing-key assertion. This is component isolation, not live capture coverage.
