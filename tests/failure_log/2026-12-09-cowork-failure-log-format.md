- date: 2026-12-09
- test: `tests/test_failure_log.py::test_every_failure_log_entry_is_its_own_well_formed_file`
- kind: test bug
- PR: #2249

New Cowork study and checkout-cache entries used links in a field whose machine-readable
contract requires a literal PR number. Restore the documented metadata format while keeping
all failure evidence and classification. The repository-wide validator covers these entries.
