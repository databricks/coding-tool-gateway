- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_short_cli_reason_does_not_capture_or_disable`
- kind: change detector
- PR: unpublished

The intended routing-off contract no longer validates manual text. The replacement test checks that short, empty and Unicode arguments do not prevent switching off or enter the automatic observation.
