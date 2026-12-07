- date: 2026-12-07
- test: `tests/test_codex_desktop_routing_probe.py::test_run_production_forwards_bytes_through_bounded_real_subprocess`
- kind: test bug
- PR: pending

The new subprocess check needed `os.environ` after an earlier autofix removed the then
unused import. Restored the import; no production behavior changed.
