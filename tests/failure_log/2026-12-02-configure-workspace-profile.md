- date: 2026-12-02
- test: `tests/test_cli.py::TestConfigureProfilesFlag::test_explicit_workspace_uses_selected_profile_for_auth`
- kind: caught regression
- PR: pending

Six default/user/global merge cases reproduced rejection of combined `--workspace`
and `--profile`, while published global runs accepted them. Configure now keeps the
explicit workspace and forwards the selected auth profile, including PAT mode.
