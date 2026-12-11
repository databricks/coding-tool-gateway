- date: 2026-12-11
- test: `tests/test_custom_oauth.py::TestLaunchCustomOAuth::test_auto_configure_receives_custom_oauth`, `test_auto_configure_does_not_clear_custom_oauth`
- kind: change detector
- PR: #2291

First-run setup now passes the launch probe decision to shared configuration.
The OAuth forwarding tests expected an exact call without that argument. The
expectations now include the default false value and retain the existing OAuth
forwarding and preservation assertions.
