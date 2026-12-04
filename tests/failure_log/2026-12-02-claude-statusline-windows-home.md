- date: 2026-12-02
- test: `tests/test_claude_statusline.py::test_native_command_reads_stdin_and_emits_only_the_colored_segment`
- kind: test bug
- PR: #2014

The subprocess fixture omitted `USERPROFILE`, so Windows could not resolve `Path.home()`.
Give the child an isolated home on both platforms; product code is unchanged.
