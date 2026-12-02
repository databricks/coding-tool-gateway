- date: 2026-12-02
- test: `tests/integration/test_ug_claude_managed_model_discovery.py::test_case_01_fresh_managed_claude_uses_admin_discovery`
- kind: test bug
- PR: this PR

The Linux and Windows staging test occasionally read the gateway cache before Claude wrote it. The picker wait now requires the expected model and the asynchronously populated cache before exit.
