- date: 2026-12-03
- test: `tests/test_databricks.py::TestSharedHostProfiles::test_login_rejects_profile_on_another_host`
- kind: caught regression
- PR: #2002

Shared-host login reused a named profile's selector without checking its host, which
could drop or replace the requested selector if the profile had changed hosts.
Both cases failed before the fix. Login now rejects that mismatch before running the CLI.
