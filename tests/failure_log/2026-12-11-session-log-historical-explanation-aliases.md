- date: 2026-12-11
- test: `tests/test_smart_router_session_log.py::test_legacy_log_keeps_ambiguous_aliases_as_unknown_offered_inventory`
- kind: caught regression
- PR: #2352

A historical record with distinct raw aliases and one normalized explanation row was
rendered as a candidate. It now keeps the offered models with eligibility unknown.
