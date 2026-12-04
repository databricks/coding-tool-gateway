- date: 2026-12-03
- test: `tests/e2e_cuj/test_cuj2_mps_mcp.py::TestCuj2CodexInference::test_cuj_codex_inference`
- kind: test bug
- PR: #2011

The request recorder retargeted its disposable runner's machine MCP URLs to the recorder alias, but left ug's saved last-applied snapshot at the upstream URL. `ug revert` correctly treated the changed files as external edits and retained them, failing CUJ teardown and subsequent setups. Retarget the snapshot, its checksum, and the workspace's managed-file fingerprint with the machine file. An offline recorder test checks these records.
