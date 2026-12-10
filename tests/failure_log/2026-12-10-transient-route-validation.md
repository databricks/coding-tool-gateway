- date: 2026-12-10
- test: `tests/test_route_validation.py::test_validation_failure_policy`
- kind: caught regression
- PR: pending

Loopback HTTP 429 and 500 responses disabled routing for the session. The shared verdict now
leaves routing enabled for HTTP 429 and 500–599 while preserving error metrics. Toggle checks
cover the same policy, including HTTP 504 with timeout text and the upper 5xx boundary.
