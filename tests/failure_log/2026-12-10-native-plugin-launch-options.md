- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_native_options_are_launch_local`
- kind: change detector
- PR: #2267

The native session fixture now supplies a separate ug skill plugin for each
launch. Verify each session observes its own plugin path instead of expecting
the empty default; retain the complete options comparison between sessions.
