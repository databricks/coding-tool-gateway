- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_foreign_namespaced_command_reaches_native_instructions`
- kind: test bug
- PR: #2267

The first version required a successful loopback inference, but the selected native binary returned 401; an existing loopback-inference test failed the same way. The command-dispatch check now asserts native transcript expansion before the expected inference failure.
