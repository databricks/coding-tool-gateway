- date: 2026-12-03
- test: `tests/test_cli.py::TestConfigureSharedStateOverlapsProbeAndListing::test_skip_model_discovery_empty_listing_falls_back_to_codex_models`
- kind: test bug
- PR: #2038

The first run of this new transport-level test failed with `KeyError: 'web_search_model'`:
`_stub_deps` replaces `discover_codex_models` with a stub returning no models, and the test
restored the real `discover_model_services` and probe but not the real Codex fallback, so the
empty UC listing never produced a web-search model. Fixed in the test by restoring
`db_mod.discover_codex_models` alongside the other real functions. No product change.
