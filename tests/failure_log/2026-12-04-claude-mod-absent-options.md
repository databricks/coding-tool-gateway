- date: 2026-12-04
- test: `tests/test_claude_mod.py::test_launch_options_preserve_empty_and_absent_values`
- kind: change detector
- PR: #2084

The exact launch-options assertion omitted the new usage reader command. The expected
options now include its empty default while retaining the absent-flag checks.
