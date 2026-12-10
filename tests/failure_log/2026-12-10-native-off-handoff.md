- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_starts_isaac_with_evidence_and_then_disables`
- kind: change detector
- PR: unpublished

The test expected the old reason form. It now checks a neutral event with the native session, pre-off environment and one ID shared by prepare and commit, without a manual submission.
