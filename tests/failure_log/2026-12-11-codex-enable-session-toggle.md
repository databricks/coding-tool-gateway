- date: 2026-12-11
- test: `tests/test_cli.py::TestHelp::test_codex_enable_smart_routing_still_toggles_the_session`
- kind: change detector
- PR: #2289

The assertion required the removed optional feedback-text argument. It now checks that enabling routing toggles the Codex session once and does not launch another session.
