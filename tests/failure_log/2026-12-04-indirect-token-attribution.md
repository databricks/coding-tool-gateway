- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_indirect_token_failures_recover`
- kind: caught regression
- PR: #2076

Router hooks, managed skill sync, Cowork routing, and Gemini refresh recovered from token
failures but reported the command operation. The token measurement now preserves token-fetch
attribution until each handler records its fallback outcome.
