- date: 2026-12-11
- test: `tests/test_codex_routing.py::test_routes_with_models_from_stored_state`
- kind: change detector
- PR: pending

The fixture's exact dataclass comparison predated persistence of the selected raw
`(model, harness)` pair. It now asserts the selected route option returned by the router.
