- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_dotted_native_gpt_child_cache_writes_preserve_savings`
- kind: caught regression
- PR: #1989

A live Codex walkthrough selected `gpt-6.1-sol`. Its cache writes were rejected
because the hosted-GPT check recognized only the canonical `gpt-6-1-sol` spelling,
so the completed session had no savings estimate.

Normalize native model IDs with the shared pricing key before checking hosted-GPT
cache-write support. The regression failed for bare, `system.ai.` and
`databricks-` aliases in both native event paths before the fix. Custom service
names still suppress unknown cache writes.
