- date: 2026-12-11
- test: `tests/test_smart_router_logs_cli.py::test_non_cowork_cli_uses_decoded_names_when_record_has_catalog_display_labels`
- kind: change detector
- PR: pending

The fixture expected every offered model to render as a candidate. It now supplies
validated candidate evidence so the test continues to check decoded display names
without treating the full offered inventory as eligible.
