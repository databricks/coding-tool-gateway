- date: 2026-12-02
- test: `TestCustomCatalogModels::test_launch_prefers_catalog_over_cached_models`, `TestLaunchCodex::test_app_server_launch_catalog_precedence`, `TestLaunchCodex::test_app_server_launch_write_failure_keeps_source_catalog`
- kind: change detector
- PR: #1989

Launch tests read temporary catalogs after exit or put user inputs inside the mocked
launch directory. All Codex launches now retire their session files. Capture the
catalog at process handoff, keep source catalogs outside the temporary launch,
and verify cleanup while retaining every model and source-preservation assertion.
