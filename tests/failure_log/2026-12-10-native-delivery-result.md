- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_delivery_result_matches_isaac_exit`
- kind: change detector
- PR: unpublished

The old test waited for delivery before completing routing-off. It now verifies the control result is independent of the detached process exit; manual delivery remains covered by Codex model-picker tests.
