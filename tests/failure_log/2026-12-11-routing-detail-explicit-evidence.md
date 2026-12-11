- date: 2026-12-11
- test: `tests/test_smart_router_logs_cli.py::test_detail_renders_all_fields_and_marks_selected`
- kind: change detector
- PR: pending

The fixture expected offered models to render as candidates. It now records explicit
candidate evidence while preserving its selected-model and detail assertions.
