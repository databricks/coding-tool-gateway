- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #1998

A deferred native router-process response repopulated the decision map after the
off command had cleared it. The child could then launch on a selected model while
attribution read the disabled controls. The native module now tracks the latest
control verdict and discards a returning selection while disabled. Python already
rechecks persisted controls after selection; the native check closes the remaining
response-delivery window. The regression runs the real module with only the external
router response deferred and preserves normal child launch without an override.
