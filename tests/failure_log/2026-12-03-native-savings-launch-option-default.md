- date: 2026-12-03
- test: `tests/native_claude/test_mod.py::test_native_options_are_launch_local`
- kind: change detector
- PR: #2014

Claude supplies the new empty receipt-path default when a launch omits it. Include the
declared defaults in both sessions' expected options, preserving the isolation assertion.
