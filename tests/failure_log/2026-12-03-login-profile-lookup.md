- date: 2026-12-03
- test: `tests/test_databricks.py::TestSharedHostProfiles::test_failed_profile_listing_never_starts_login`
- kind: caught regression
- PR: #2002

Failed profile enumeration was treated as an empty list when choosing a login profile,
allowing a generated name to overwrite an existing profile. Workspace-ID login now
uses one strict metadata snapshot for selection, saved selectors, and name collisions.
