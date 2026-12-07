- date: 2026-12-07
- test: `tests/test_codex_desktop_routing_probe.py::test_status_emits_only_correlated_decision_fields`
- kind: test bug
- PR: pending

The shared fixtures had already created the temporary `.ucode` directory. The new
status test now reuses that directory when preparing synthetic decision records.
