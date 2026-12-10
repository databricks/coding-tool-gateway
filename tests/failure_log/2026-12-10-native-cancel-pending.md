- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_cancel_clears_pending_without_upload`
- kind: change detector
- PR: unpublished

An explicit off now completes immediately instead of opening a pending form. The test retains cancel-state cleanup coverage without manufacturing an off-form interaction.
