- date: 2026-12-03
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2065

Three new failure-log entries used "not created" instead of the required PR number. Filled in #2065; the format validator is included in the focused checks.
