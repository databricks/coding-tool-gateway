- date: 2026-12-04
- test: `tests/test_mcp_web_search_concurrency.py::test_async_token_oserror_reports_failure_and_keeps_jsonrpc_response`
- kind: caught regression
- PR: #2076

An `OSError` from web-search token acquisition reached asynchronous completion without a metric.
The token boundary now records the terminal error and preserves the existing JSON-RPC response.
