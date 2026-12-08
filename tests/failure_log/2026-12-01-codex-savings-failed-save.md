- date: 2026-12-01
- test: `tests/test_codex_savings.py::test_failed_usage_save_stays_hidden_on_idle`
- kind: caught regression
- PR: #1989

After a save failed, an idle footer refresh could display a previous snapshot
despite newer pending or incomplete work. The refresh now checks the live
accounting state before pricing the saved snapshot. Both native collaboration
formats reproduced the failure for pending and incomplete usage.
