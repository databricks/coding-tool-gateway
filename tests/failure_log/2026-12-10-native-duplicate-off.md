- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_duplicate_off_cannot_bypass_open_selector`
- kind: change detector
- PR: unpublished

Explicit routing-off no longer opens a selector. The replacement preserves duplicate-command protection by checking the native command is consumed once and emits one event.
