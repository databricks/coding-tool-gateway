- date: 2026-12-02
- test: `tests/test_codex_savings.py` collection
- kind: caught regression
- PR: #1989

Validation of the merge with main caught a missing `contextmanager` import after
main removed the old Codex runtime proxy. The savings lifecycle still uses that
decorator. Restore the import for its two context managers.
