- date: 2026-12-07
- test: `tests/test_integration_contract.py::test_latest_harness_drives_the_newest_vscode_and_copilot`
- kind: change detector
- PR: pending

Adding a manual Desktop-only run changed the matrix from literal YAML entries to a conditional JSON matrix. The test failed on the old YAML spelling although the default VS Code runner and marker remained unchanged. It now checks the decoded matrix entry, retaining the existing version, checksum, and invocation assertions.
