- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_rejects_inspection_of_another_session`
- kind: change detector
- PR: unpublished

Automatic routing-off no longer calls the manual target inspector. The test exercises the retained manual inspection function directly and still rejects a different session's response.
