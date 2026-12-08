- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_recovered_inherited_session_follows_workspace_preference`
- kind: caught regression
- PR: #2235

Automatic status initialization and recovery converted inherited routing into an explicit session
on value. After the workspace preference changed to off, status still returned enabled.

Controls now retain whether they inherit the workspace default. Recovery preserves that mode and
status synchronizes the native effective flag, while explicit on/off remain session choices.
