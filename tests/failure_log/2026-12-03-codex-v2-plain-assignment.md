- date: 2026-12-03
- test: `tests/integration/test_ug_codex_v2_routing.py::test_ug_codex_native_v2_plain_assignment_routing[split]`
- kind: test bug
- PR: pending

The explicit routing flag selected the orchestration default, and the parent added the
orchestrator's owner contract to the child assignment despite the test's exact-message
prompt. The test now selects the routing-only preset, retaining its exact plaintext,
routing decision, and child execution checks.
