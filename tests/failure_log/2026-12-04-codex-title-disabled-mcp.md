- date: 2026-12-04
- test: `tests/test_codex_metadata.py::test_temporary_thread_keeps_footer_disabled_with_valid_transport`
- kind: caught regression
- PR: pending

Codex's temporary title thread disables MCP servers with an enabled-only entry, which replaces UG's launch-only server transport and fails configuration validation. Retain the disabled state and supply UG's transport.
