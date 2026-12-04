- date: 2026-11-30
- test: `tests/test_codex_runtime.py::test_rejected_request_does_not_evict_an_activated_parent`
- kind: caught regression
- PR: #1150

Thread eviction ran before request validation, so a rejected request could erase a parent activation; eviction now happens only after preparation succeeds.
