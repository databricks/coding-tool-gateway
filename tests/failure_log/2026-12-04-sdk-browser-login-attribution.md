- date: 2026-12-04
- test: `tests/test_custom_oauth.py::TestCustomClientToken::test_browser_failure_at_caller_boundary`
- kind: caught regression
- PR: #2076

SDK browser-login failures were attributed to the caller command after the login measurement
stopped reporting immediately. The login operation is now deferred through the wrapped cause
until the caller records one event with its recovered or terminal outcome.
