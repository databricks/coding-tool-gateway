- date: 2026-12-11
- test: `tests/test_cli.py::TestHelp::test_codex_smart_routing_flags_combine_into_one_choice`
- kind: change detector
- PR: #2289

The assertion required the removed optional feedback-text argument. It now checks the requested routing choice while retaining the launch-policy assertions.
