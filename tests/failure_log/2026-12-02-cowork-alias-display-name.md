- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #1957

The new gateway-alias case failed in the real native extension host with the old module because it ignored the profile display label. Display metadata now travels alongside the original routed ID. The native case passes and asserts readable card text while the spawn retains the exact alias; Python coverage checks candidate and request identity as well.
