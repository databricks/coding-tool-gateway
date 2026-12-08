- date: 2026-12-08
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2235

The Cowork regression record used a Markdown link in its PR header. The failure-log
contract requires a bare PR number. Restore the required header format; the
validator and product behavior are unchanged.
