- date: 2026-12-10
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2289

The new entries retained an unpublished PR placeholder after publication. Replace it with the assigned PR number so the existing format validator can read the entries. No application behavior or test assertion changed.
