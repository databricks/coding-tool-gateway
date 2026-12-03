- date: 2026-12-03
- test: `tests/test_cli.py::TestConfigureSharedStateCachedGatewayVerification::test_unreachable_probe_leaves_the_saved_record_untouched`
- kind: change detector
- PR: #2039

The previous assertion retained a contradicted verification after a failed probe. The updated test requires durable invalidation and preserves the current workspace on a failed switch.
