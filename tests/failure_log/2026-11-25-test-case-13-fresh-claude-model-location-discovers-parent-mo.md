- date: 2026-11-25
- test: `tests/integration/test_ug_claude_model_discovery.py::test_case_13_fresh_claude_model_location_discovers_parent_models`
- kind: pending investigation
- PR: #1830

Run 45515113144, job 138873832894, artifact 14977702903: the picker opened, but the discovered-model readiness wait expired. Its final screen matches all three IDs in the prior passing configured case's cache, whose expected IDs come from the same module fixture. The failing case did not retain its own cache or timing, so a failing fresh-session cache-ready gate versus screen/cache state arriving too late for the 0.3-second stable window remains unproven. Failure diagnostics now capture the expected IDs and redacted cache contents.
