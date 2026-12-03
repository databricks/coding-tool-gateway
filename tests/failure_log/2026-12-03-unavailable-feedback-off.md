- date: 2026-12-03
- test: `tests/test_smart_router_feedback.py::test_unavailable_native_collection_keeps_routing_on`
- kind: change detector
- PR: not created

The test expected feedback preparation failures to block off. The requested contract disables routing without preparing feedback; it now verifies successful disable with no Isaac calls.
