- date: 2026-12-03
- test: `TestConfigureProfilesFlag::test_pat_workspace_mismatch_stops_before_authentication`
- kind: caught regression
- PR: #2002

All three configure scopes accepted a PAT profile for another workspace ID on the same host.
They now reject the mismatch before authentication; OAuth account-token reuse remains supported.
