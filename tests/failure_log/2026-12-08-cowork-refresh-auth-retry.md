- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_profile_refresh_auth_failure_remains_disabled_until_retry`, `tests/test_cowork_routing.py::test_profile_edit_revalidates_before_next_orchestration`
- kind: caught regression
- PR: #2235

Changed-profile prompt hooks attempted authentication, and failed refreshes repeated that attempt
on each prompt or status call. The no-auth assertions failed before the correction.

Prompts now only consume cached verdicts. Native main-turn status validates changed inputs once;
a failed attempt leaves routing and attribution disabled until startup, routing, or explicit on
retries it. Successful validation resumes orchestration without repeated authentication.
