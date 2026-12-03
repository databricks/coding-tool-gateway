- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_configure_preserves_claude_names_and_model_order_and_duplicates`
- kind: change detector
- PR: pending (AIGTWY-5758 custom-service follow-up)

Custom-service Desktop IDs intentionally migrate to numeric aliases when discovery
advertises support. Updated expected profile IDs (or the capability lookup) while
retaining full FQN labels, source headers, selection/order and existing Claude metadata.
Raw-ID fallback remains covered when support is unavailable.
