- date: 2026-12-10
- test: `tests/test_codex_catalog.py::test_fallback_uses_200k_window_without_changing_tool_capabilities`
- kind: caught regression
- PR: https://github.com/databricks/unity-gateway/pull/2272

Models without native or known hosted metadata inherited a 32,768-token catalog
window, causing premature compaction in a real Neon session. The generic fallback
now uses 200,000 tokens without changing reasoning or tool capabilities, and
preserves explicit baseline compaction limits. Known model windows retain precedence.
