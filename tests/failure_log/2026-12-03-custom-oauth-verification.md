- date: 2026-12-03
- test: `tests/test_cli.py::TestConfigureSharedStateCachedGatewayVerification::test_custom_oauth_change_reprobes`
- kind: test bug
- PR: #2039

The new test omitted listing responses required after a probe, exhausting the fake transport. The fixture now supplies both listing responses and separately checks probe calls.
