- date: 2026-11-30
- test: `tests/test_desktop_configure_cli.py::test_custom_model_location_replaces_default_desktop_inventory`
- kind: change detector
- PR: #1958

During development, the catalog test double was updated to check alias negotiation. Existing profile and model-source assertions remained intact. The final implementation uses local encoding without negotiation.
