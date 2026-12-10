- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_off_after_reenable_identifies_current_task`
- kind: caught regression
- PR: unpublished

The new event ID used file identity and timestamps, which can all repeat during a rapid off/on/off. Allocate one UUID per accepted transition and reuse it for prepare and commit; the test verifies a later transition has a different ID.
