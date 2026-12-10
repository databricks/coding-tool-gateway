- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_upload_start_failure_keeps_off`
- kind: change detector
- PR: unpublished

Automatic routing-off no longer returns a manual submission delivery state. The test keeps the observable guarantee that a failed capture launch leaves routing off.
