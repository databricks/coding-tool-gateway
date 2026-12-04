- date: 2026-12-04
- test: `tests/test_codex_savings.py::test_cold_resume_preserves_accounting_but_hides_an_unverifiable_estimate`
- kind: caught regression
- PR: #2084

The report ignored the collector scope and labeled every snapshot historical. It now checks the current launch and session status.
