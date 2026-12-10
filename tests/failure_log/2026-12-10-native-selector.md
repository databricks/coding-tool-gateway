- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_selector_collects_within_toggle_call`
- kind: change detector
- PR: unpublished

The reason selector is intentionally absent for explicit routing-off. Its replacement checks that all former answer cases leave the selector unused; manual model selection retains separate form coverage.
