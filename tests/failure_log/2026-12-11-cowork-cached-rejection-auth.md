- date: 2026-12-11
- test: `tests/test_cowork_routing.py::test_session_validation_disables_unsupported_models`
- kind: caught regression
- PR: #2290

Child hooks fetched credentials before reading a matching cached rejection. A token
failure could replace the rejection with a retryable authentication failure. Both
existing rejection cases failed when the test forbade authentication and validation
for unchanged candidates. Check the cached rejection first; changed inputs and an
explicit on request can still retry.
