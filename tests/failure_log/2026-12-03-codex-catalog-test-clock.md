- date: 2026-12-03
- test: `tests/test_codex_catalog.py::test_prepare_catalog_resolves_custom_destinations_with_selected_credentials`
- kind: test bug
- PR: #1989

Windows CI passed the selected endpoint and credential assertions but failed
the timeout-bound assertion, which used the runner's clock. Individual timeout
values were not retained. Control time in this credentials test and preserve
its bound assertion; the separate shared-budget test still advances time and
checks that expired lookups do not run. No production timing changes.
