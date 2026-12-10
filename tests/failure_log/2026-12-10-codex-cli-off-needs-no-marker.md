- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_codex_cli_off_needs_the_marker_in_omnigent`
- kind: change detector
- PR: unpublished

Routing-off no longer needs a reason or a manual-feedback marker. The replacement test covers the same launch modes and verifies that an existing Omni manual-feedback marker suppresses a duplicate automatic report.
