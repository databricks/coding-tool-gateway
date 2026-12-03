- date: 2026-12-02
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #1957

Cowork failure-log entries used Markdown links in the PR field, which requires a bare PR number. Restore the documented header format without changing the validator or entry contents. The contract failure reproduced locally before the correction.
