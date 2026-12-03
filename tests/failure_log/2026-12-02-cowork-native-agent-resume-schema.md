- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_toggles_attribute_messages_requests`
- kind: test bug
- PR: #1998

An exploratory wire assertion supplied `resume` to the native Agent tool, but the
2.1.317 schema exposes no such argument. The engine launched a fresh child, so its
current disabled recipe was correct. Removed that invalid scenario. The test now
checks actual parent and child HTTP bodies during on/off/on, including the first
request and the parent request after each child. Native extension-event tests
separately exercise stored snapshots; this wire test makes no resume claim.
