- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_off_waits_for_correlated_turn_start_reply`
- kind: change detector
- PR: unpublished

After the correlated native reply, the accepted action now queues prepare and commit instead of opening a form. Failed or unrelated replies still cannot authorize the change.
