- date: 2026-12-04
- test: `tests/test_published_agent_config.py::TestGlobalCli::test_no_cached_sign_in_signs_in_before_deciding`
- kind: caught regression
- PR: #2076

The global configure retry succeeded without reporting the recovered token failure. The focused
regression run had one failure and three passing terminal controls before the fix. The caller now
reports recovery after the retry succeeds and reports terminal errors before converting them to exits.
