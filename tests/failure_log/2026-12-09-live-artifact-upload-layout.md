- date: 2026-12-09
- test: `tests/test_setup_build_cache.py::test_live_upload_preserves_root_reports_and_separates_prebuild`
- kind: test bug
- PR: #2249

Normal CI run 48394594920, coverage job 148636166396, failed because shared live
artifacts lacked root-level shard reports and JUnit XML. Adding ug-live-build paths
to the live upload moved its common ancestor to runner.temp, nesting the reports
under ug-integration/. No product source changed.

Keep the original live artifact paths and name. Upload checkout prebuild versions,
logs and wheels separately under checkout-build-<artifact-name>, which does not
match the shard consumers' download patterns. Failure diagnostics still upload
when checkout prebuild fails. Regression cases model both successful and failed
prebuild layouts from the actual upload declarations and run the unchanged shard
coverage consumer against all expected lanes. Both cases failed before the fix.
