- date: 2026-12-02
- test: `TestConfigureProfilesFlag::test_mismatched_profile_host_fails_before_authentication`, `TestSharedHostProfiles::test_login_reuses_a_profile_on_the_host`
- kind: caught regression
- PR: #2002

Review regressions reproduced cross-host profile reuse and a dropped workspace selector
on named-profile login. Configure now checks the profile host before authentication,
and login carries the selected workspace even when reusing a profile.
