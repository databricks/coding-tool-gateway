- date: 2026-12-03
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #1997

The registered logs command returned blank text for a failed reader with no stdout,
and displayed truncated output as complete. The existing native-host case now
covers both failures and process timeouts, while retaining lookup error text.
The old handler fails the retry-guidance assertion; the fixed handler passes.
