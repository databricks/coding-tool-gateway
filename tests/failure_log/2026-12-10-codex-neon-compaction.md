- date: 2026-12-10
- test: `tests/test_codex_catalog.py::test_neon_uses_catalog_window_without_changing_tool_capabilities`
- kind: caught regression
- PR: not published

Neon inherited the generic 32,768-token catalog window. The regression failed with
32768 instead of 1048576, matching first-turn compaction in a real Codex session.
The metadata builder now uses Neon's catalogued input window without changing
compaction tuning or other model and tool capabilities.
