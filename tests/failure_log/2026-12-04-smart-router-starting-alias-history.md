- date: 2026-12-04
- test: `tests/native_claude/test_mod.py::test_savings_mod_resolves_the_starting_alias`
- kind: change detector
- PR: #2084

All three alias variants pinned the complete old savings snapshot. Fresh snapshots
now include an empty requests list and a request-history-completeness marker. The
expected document includes these intended fields; alias resolution, session identity,
baseline and empty-usage assertions remain unchanged.
