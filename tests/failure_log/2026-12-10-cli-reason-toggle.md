- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_cli_reason_toggles_without_capturing_or_uploading`
- kind: change detector
- PR: unpublished

This case expected a missing reason to block routing-off. It now verifies that optional reasons do not become manual submissions while ordinary session controls still change.
