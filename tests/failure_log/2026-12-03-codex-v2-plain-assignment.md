- date: 2026-12-03
- test: `tests/integration/test_ug_codex_v2_routing.py::test_ug_codex_native_v2_plain_assignment_routing[split]`
- kind: test bug
- PR: #2043

The parent added an orchestration contract to the child assignment, despite the test's
exact-message prompt. The test now explicitly enables orchestration, requires the requested
text at the start of the native message, optionally enclosed by BEGIN and END lines, and
checks the full message against routing, audit, and child execution evidence.
