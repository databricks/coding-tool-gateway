- date: 2026-12-03
- test: `tests/test_smart_router_feedback.py::test_native_toggle_failure_does_not_cancel_feedback_or_request_approval`
- kind: change detector
- PR: not created

The test expected feedback to start before a failed controls write. Off no longer collects feedback; it now verifies the write error, unchanged routing, and no question or Isaac calls.
