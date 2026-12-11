- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_starts_isaac_with_evidence_and_then_disables`
- kind: change detector
- PR: #2289

Routing-off no longer asks the manual target inspector for a prior task. This case checks that the native event carries session identity without inventing a task selector.
