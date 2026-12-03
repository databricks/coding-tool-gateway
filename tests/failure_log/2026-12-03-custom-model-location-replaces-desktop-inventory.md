- date: 2026-12-03
- test: `tests/test_desktop_configure_cli.py::test_custom_model_location_replaces_default_desktop_inventory`
- kind: change detector
- PR: pending (AIGTWY-5758 custom-service follow-up)

Desktop now normalizes the discovered custom-service legacy alias to a numeric alias.
Kept the full entity-name label and custom-schema header assertions in all three
configure entry paths; updated only the intended Desktop ID contract.
