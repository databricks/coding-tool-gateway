- date: 2026-12-01
- test: `tests/test_codex_savings.py::test_spawn_without_child_events_hides_partial_totals`
- kind: caught regression
- PR: #1989

A spawn receipt without any child turn events left earlier savings visible and
omitted the new child's cost. The native demo exposed the legacy collaboration
path's missing child events. Accounting now keeps those totals pending until it
observes the child, whether or not that child was routed.
