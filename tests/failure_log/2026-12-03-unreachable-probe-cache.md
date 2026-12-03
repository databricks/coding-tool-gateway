- date: 2026-12-03
- test: `tests/test_cli.py::TestConfigureSharedStateCachedGatewayVerification::test_unreachable_probe_clears_saved_record_and_forces_reprobe`
- kind: caught regression
- PR: #2039

A failed probe left contradicted verification on disk. The production fix durably invalidates it while leaving state unchanged on a failed workspace switch.
