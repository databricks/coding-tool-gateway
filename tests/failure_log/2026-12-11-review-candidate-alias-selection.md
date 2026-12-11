- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_gateway_wrappers_and_context_hint_preserve_valid_explanation`, `tests/test_claude_smart_routing_v2.py::test_unoffered_selected_harness_is_not_saved`, `tests/test_claude_smart_routing_v2.py::test_identical_duplicate_offers_resolve_missing_selected_harness`
- kind: caught regression
- PR: #2352

Bot review found that the explanation parser accepted a bare custom catalog ID for a
hinted offer while candidate classification dropped it. Classification and historical
readback now reuse explanation aliases. Native detail matches the selected raw pair,
including when a CLI projection has no explanation text. Unoffered harnesses no longer
enter selected evidence, and identical offered duplicates resolve to one pair.
Focused regressions failed before the corrections and pass afterward.
