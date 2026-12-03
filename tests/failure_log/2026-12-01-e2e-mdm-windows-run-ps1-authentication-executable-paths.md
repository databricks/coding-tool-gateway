- date: 2026-12-01
- test: `tests/e2e_mdm_windows/run.ps1` authentication executable paths
- kind: test bug
- PR: #1713

Run 46701128790 reached real SYSTEM provisioning, then failed the Claude helper check. Executable path checks now use Windows case-insensitive semantics while preserving the command and workspace requirements; failures print redacted actual and expected values. The exact prior helper string was not logged. Run 46724021022 passed the case-variation unit check, both agents' authentication settings checks, and both real inference launches.
