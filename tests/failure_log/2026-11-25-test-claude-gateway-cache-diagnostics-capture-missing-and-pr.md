- date: 2026-11-25
- test: `tests/test_integration_contract.py::test_claude_gateway_cache_diagnostics_capture_missing_and_present_cache`
- kind: test bug
- PR: #1830

Nested JSON escaping hid quoted or backslashed credentials from artifact redaction; cache text is now redacted before the outer JSON encoding.
