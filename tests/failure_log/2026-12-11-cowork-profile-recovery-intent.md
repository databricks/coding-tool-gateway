- date: 2026-12-11
- test: `tests/test_cowork_routing.py::test_profile_unavailability_preserves_requested_routing`, `tests/test_cowork_routing.py::test_profile_edit_validates_before_orchestration`, `tests/test_cowork_routing.py::test_profile_recovery_preserves_workspace_inheritance`
- kind: caught regression
- PR: #2290

Empty or rejected live profiles overwrote the user's routing request with off, so
restoring models could not recover. Prompt context also reused a verdict for different
candidates. Keep the effective flag separate from requested routing in the existing
controls file, and revalidate changed inputs once before resuming orchestration.
Tests restore profiles after empty, rejected, timed-out and unauthenticated states,
preserve explicit off, retain on requests that fail validation, follow inherited workspace
settings, and reject repeated validation for unchanged unavailable inputs.
