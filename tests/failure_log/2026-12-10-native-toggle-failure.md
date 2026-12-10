- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_toggle_failure_does_not_cancel_feedback_or_request_approval`
- kind: change detector
- PR: unpublished

The automatic event is committed only after the control write succeeds. The replacement test checks that a failed write cannot create a completed routing-off observation and retains the permission-error checks.
