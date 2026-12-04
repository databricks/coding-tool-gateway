- date: 2026-12-01
- test: `tests/test_codex_savings.py::test_shared_pricer_compares_routed_child_with_main_and_deduplicates`
- kind: caught regression
- PR: #1989

Codex 0.171.0 emits `subAgentActivity` items for v2 spawns. Accounting accepted
only legacy collaboration items, so it could not attribute a completed v2
child's usage. The adapter now matches the v2 item ID to the routing hook's
call ID. Existing accounting cases exercise both native formats, including
late receipts, model mismatches and unrouted children.
