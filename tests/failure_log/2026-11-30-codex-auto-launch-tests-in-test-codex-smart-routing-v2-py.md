- date: 2026-11-30
- test: Codex Auto launch tests in `test_codex_smart_routing_v2.py`
- kind: caught regression
- PR: #850

The shared Auto constant was removed while changing Claude's version predicate, but Codex still uses it. Restore the import without changing either launch policy.
