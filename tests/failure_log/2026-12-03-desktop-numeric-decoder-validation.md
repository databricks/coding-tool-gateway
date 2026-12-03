- date: 2026-12-03
- test: `tests/test_claude_routing.py::test_gateway_desktop_alias_preserves_malformed_ids`
- kind: caught regression
- PR: #1958

Six new cases failed because the shared decoder accepted controls, whitespace, custom
namespaces and arbitrary outer hints as model identities. Decode only printable,
non-whitespace `system.ai` names with known context hints. Preserve rejected input verbatim.
