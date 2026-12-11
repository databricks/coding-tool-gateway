- date: 2026-11-30
- test: `tests/test_claude_header_mod.py::test_header_mod_active_rejects_retargeted_marketplace_with_current_files`
- kind: change detector
- PR: #1809

Main renamed the managed-mod file helper; the test now uses the existing shared helper and retains the source-retargeting assertions.
