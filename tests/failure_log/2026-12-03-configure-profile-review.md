- date: 2026-12-03
- test: `TestParseProfileOption::test_combined_options_still_require_one_workspace_and_profile`, `TestSharedHostProfiles::test_login_preserves_existing_profile_workspace`
- kind: caught regression
- PR: #2002

Malformed workspace lists reached profile lookup before input validation; shared-host login
rebound explicit and inferred profiles to the target workspace. Four cases failed before the
fixes. Login now preserves the profile's selector while UG saves its target.
