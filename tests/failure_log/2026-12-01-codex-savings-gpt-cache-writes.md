- date: 2026-12-01
- test: `tests/test_codex_savings.py::test_native_gpt_cache_writes_use_shared_base_rates`
- kind: caught regression
- PR: #1989

A real GPT-6-Sol Codex task reported cache writes, which the adapter rejected
because native usage omits their TTL. Known hosted GPT Responses models already
have a base-write pricing rule in the shared pricer. Codex now reuses that rule,
subtracts writes from ordinary input and retains their explicit base-rate split.
Unknown models and missing rates still suppress the estimate.
