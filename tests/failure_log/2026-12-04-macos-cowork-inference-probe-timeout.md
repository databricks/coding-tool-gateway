- date: 2026-12-04
- test: `tests/test_macos_cowork_harness.py::test_terminal_timeout_stops_process_and_preserves_final_evidence`
- kind: change detector
- PR: #2097

The test forced the terminal deadline by patching the removed `TERMINAL_TIMEOUT_SECONDS` constant. The deadline is now derived per capability by `terminal_timeout_seconds`, so the test patches that function instead. Product behavior is unchanged.
