- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_short_reason_ends_attempt_without_reopening`
- kind: change detector
- PR: unpublished

Explicit routing-off no longer needs text entry. The replacement retains the former input cases and verifies the prompt is never called; the manual model picker still validates its reason.
