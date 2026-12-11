- date: 2026-12-11
- test: `tests/test_smart_router_logs_cli.py::test_json_projects_decoded_names_without_changing_identity_or_history`
- kind: change detector
- PR: pending

The fixture tagged an offered inventory as backend candidate evidence while including
an invalid null harness. It now uses valid offered pairs, preserving display-name and
record-identity coverage.
