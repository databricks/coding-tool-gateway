- date: 2026-11-30
- test: `tests/test_desktop_setup.py::test_desktop_safe_models_preserve_configured_source`
- kind: test bug
- PR: #1958

New cases used incorrect state keys for schema/provider selection. Corrected the fixture input.
