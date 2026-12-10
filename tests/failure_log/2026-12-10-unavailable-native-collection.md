- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_unavailable_native_collection_keeps_routing_on`
- kind: change detector
- PR: unpublished

The intended behavior now allows routing-off when Isaac is unavailable or capture fails. The replacement test checks that the control change succeeds without waiting for collection.
