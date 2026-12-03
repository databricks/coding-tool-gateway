- date: 2026-12-03
- test: `tests/test_codex_savings.py::test_collector_start_failure_hides_previous_savings`
- kind: caught regression
- PR: #1989

An injected accounting-constructor failure escaped the worker's cleanup guard
and left its previous savings snapshot visible until expiry. The regression
test failed in both native receipt variants. Guard worker initialization and
publish an unavailable estimate on failure.
