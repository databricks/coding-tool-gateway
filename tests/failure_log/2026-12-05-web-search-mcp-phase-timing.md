- date: 2026-12-05
- test: `tests/test_e2e.py::TestWebSearchMcpSubprocess::test_subprocess_initialize_list_and_call`
- kind: pending investigation
- PR: #2147

Run 47538326806, job 145731291693 passed all 16 Gateway cases but exceeded the run budget (81.348s > 65s); the final MCP subprocess case occupied about 72s between completion log lines.
The delay within startup, initialization, tool call or exit remains unresolved. Capture bounded, correlated process/MCP reply phases in `web-search-mcp-phases-<runner OS>` without payloads or credentials.
Real-process regressions cover phase capture, timeout/early-exit cleanup and privacy. Native Windows capture passed in run 47543352253; the original delay remains unresolved. Protocol assertions, the 120s deadline and budgets are unchanged.
