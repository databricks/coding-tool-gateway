- date: 2026-12-03
- PR: #2002
- caught regression: malformed workspace lists reached profile lookup before input validation;
  shared-host login rebound explicit and inferred profiles to the target workspace. Four cases
  failed before the fixes. Login now preserves the profile's selector while UG saves its target.
- change detector: `TestGlobalCli::test_mcp_servers_are_listed_as_the_run_signed_in` lacked
  profile metadata after strict validation was added; its fixture now supplies the selected profile.
