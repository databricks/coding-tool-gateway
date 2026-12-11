- date: 2026-12-03
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2051

New follow-up failure logs used temporary PR placeholders. The log contract requires
a numeric PR reference; filled in the created custom-service PR number.
