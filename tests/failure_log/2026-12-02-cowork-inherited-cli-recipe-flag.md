- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_toggles_attribute_messages_requests`
- kind: caught regression
- PR: #1998

With inherited `ENABLE_SMART_ROUTING_V2=1`, actual native parent and child HTTP
requests kept the active recipe after Cowork was turned off. The recipe module
combined that unrelated CLI flag with Cowork's disabled subagent switch. Cowork
snapshots now ignore the CLI full-routing flag and use this task's own controls.
The native HTTP journey and stored-snapshot extension test retain the inherited
flag while asserting active, DISABLED and restored attribution. CLI sessions
without Cowork controls preserve their existing flag handling.
