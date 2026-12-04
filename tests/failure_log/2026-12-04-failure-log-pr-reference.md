- date: 2026-12-04
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2077

The Auto savings failure-log entry used `pending` instead of a numeric PR reference,
which failed the entry-format contract. Updated the reference to #2077.
