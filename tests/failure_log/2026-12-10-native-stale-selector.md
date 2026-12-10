- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_invalid_selector_response_never_submits`
- kind: change detector
- PR: unpublished

Explicit routing-off no longer consumes selector answers. The replacement verifies stale or malformed answers cannot create manual text submissions.
