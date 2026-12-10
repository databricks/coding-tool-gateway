- date: 2026-12-10
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2267

The two Smart Router alias entries used a URL and a pending placeholder in the PR
field. The validator requires a numeric PR reference; both now use #2267.
