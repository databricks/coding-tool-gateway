- date: 2026-12-04
- test: `tests/test_codex_savings.py::test_usage_scope_does_not_apply_another_sessions_status`
- kind: caught regression
- PR: #2084

The report ignored the collector scope and labeled every snapshot historical. It now checks the current launch and session status.
