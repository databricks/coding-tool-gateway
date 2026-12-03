- date: 2026-12-02
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_toggles_attribute_messages_requests`
- kind: caught regression
- PR: #1998

The first native Messages request had no recipe because the Cowork module initialized its environment after the managed recipe plugin's startup and first turn hook. A managed environment-set observer now initializes the recipe when Cowork publishes its controls. Actual HTTP bodies verify the configured recipe, DISABLED after off, and the configured recipe after on. Separate native extension tests retain main-turn and launched-child attribution across toggles and resumed children. This protocol test uses controlled upstream responses and does not establish Desktop UI or live gateway success.
