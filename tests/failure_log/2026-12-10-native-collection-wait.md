- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_canceled_collection_clears_pending_and_never_submits`
- kind: change detector
- PR: unpublished

The old test waited for a form that explicit routing-off no longer opens. Its replacement verifies routing-off completes without awaiting the collection coroutine.
