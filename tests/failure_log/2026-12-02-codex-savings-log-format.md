- date: 2026-12-02
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #1989

The new request-ID and model-alias regression entries omitted the failure log's
required header fields. Added the existing date, test, kind and PR fields; the
contract test and product behavior are unchanged.
