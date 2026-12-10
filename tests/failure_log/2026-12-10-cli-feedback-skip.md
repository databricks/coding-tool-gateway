- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_cli_feedback_skip_disables_without_a_reason`
- kind: change detector
- PR: unpublished

Routing-off no longer requires a reason. The updated case keeps the explicit skip guarantee: routing changes without launching Isaac feedback.
