- date: 2026-11-30
- test: `tests/test_gateway_proxy.py::test_compaction_with_retained_spawn_history_never_synthesizes_wait`
- kind: caught regression
- PR: #1150

The compact endpoint was not passed into runtime classification, allowing a synthetic wait in place of a compaction result.
