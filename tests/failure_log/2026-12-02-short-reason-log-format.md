- date: 2026-12-02
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #1995

The two initial short-reason entries used a pending PR placeholder, which the
failure-log contract rejects. Both entries now identify this PR. The contract
test and its accepted format are unchanged.
