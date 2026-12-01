- date: 2026-11-30
- test: `tests/test_codex_runtime.py::test_malformed_plaintext_collaboration_arguments_reach_native_validation`
- kind: caught regression
- PR: #1150

Malformed JSON and empty plaintext messages aborted the relay instead of reaching native tool validation; opaque arguments still fail closed.
