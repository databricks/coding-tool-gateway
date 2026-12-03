- date: 2026-12-03
- test: `tests/test_integration_runner.py::test_acquisition_command_timeout_fails_without_retry`
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2069

The new timeout regression initially replaced time.sleep on the shared standard-library
module, so subprocess.wait's process-reaping sleep triggered the no-retry assertion.
The test now replaces only the runner's clock reference, leaving subprocess cleanup
untouched. The real child still times out, is cleaned up, and starts only once.
