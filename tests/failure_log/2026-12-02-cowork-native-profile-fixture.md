- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_toggles_attribute_messages_requests`
- kind: change detector
- PR: #1998

The native protocol fixture configured routing without an active Desktop profile, so the new workspace guard correctly rejected its session controls. The isolated native home now includes the matching generated profile and selection. All request-body and on/off/on attribution assertions remain unchanged.
