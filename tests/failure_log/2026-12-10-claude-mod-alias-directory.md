- date: 2026-12-10
- test: `tests/test_claude_mod.py::test_launch_options_resolve_versions_without_mutating_input`, `tests/test_claude_mod.py::test_launch_options_preserve_empty_and_absent_values`
- kind: change detector
- PR: #2267

The launch options gained the alias ownership directory, but both full-dictionary expectations omitted it. The expectations now include the default directory.
