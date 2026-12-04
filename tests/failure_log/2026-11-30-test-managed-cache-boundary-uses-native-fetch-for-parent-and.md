- date: 2026-11-30
- test: `tests/native_claude/test_mod.py::test_managed_cache_boundary_uses_native_fetch_for_parent_and_child`
- kind: test bug
- PR: #1809

On the local namespace configuration, the root bind left `/dev` unusable and Python's router subprocess failed to initialize randomness. The sandbox now creates its own device directory and the CI prerequisite checks randomness.
