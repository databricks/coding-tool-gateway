- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_nested_child_receipt_uses_its_native_agent_identity`
- kind: caught regression
- PR: #1989

Nested children could not match their routing receipts. Record the spawning agent's
identity rather than the root session identity for both native collaboration versions.
