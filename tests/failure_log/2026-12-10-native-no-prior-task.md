- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_without_prior_task_uses_isaacs_empty_task_selector`
- kind: change detector
- PR: unpublished

Routing-off no longer asks the manual target inspector for a prior task. This case checks that the native event carries session identity without inventing a task selector.
