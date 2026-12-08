- date: 2026-12-02
- test: `tests/test_cli.py::TestConfigureProfilesFlag::test_explicit_workspace_uses_selected_profile_for_auth`
- kind: caught regression
- PR: #2002

Configure rejected combined `--workspace`/`--profile` outside published global runs.
It now uses the explicit workspace with the selected auth profile in every scope.
