- date: 2026-12-10
- test: `tests/test_codex_catalog.py::test_provider_prefixed_gpt_fallback_preserves_service_identity`
- kind: change detector
- PR: #2272

The prefixed GPT fallback test expected the previous 32,768-token window. The
expectation now matches the 200,000-token fallback while preserving native metadata coverage.
