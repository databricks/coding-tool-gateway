- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_off_does_not_wait_for_collector_exit`
- kind: change detector
- PR: #2289

The old test waited for delivery before completing routing-off. It now verifies that routing-off never polls or waits for the detached collector; manual delivery remains covered by Codex model-picker tests.
