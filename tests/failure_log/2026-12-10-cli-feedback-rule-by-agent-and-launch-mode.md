- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_cli_feedback_rule_by_agent_and_launch_mode`
- kind: change detector
- PR: unpublished

The old test required a form or no capture on native routing-off. It now checks the automatic prepare/commit event and the original session identity across Claude, Codex and Omni launch modes.
