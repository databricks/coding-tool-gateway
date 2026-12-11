- date: 2026-12-09
- test: `tests/e2e_cuj/test_cuj3_models.py::TestCatalogDiscovery::test_catalog_discovery_codex_smart_router_usage`
- kind: test bug
- PR: #2247

The routed test left its interposer log in a class-scoped session shared with later
unrouted cases, making their no-routing assertions fail. Give the routed journey a
separate class-scoped session. The live routed case also reported unsupported routing;
that separate failure still needs investigation and a live rerun.
