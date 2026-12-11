- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_explanation_fallback_rejects_distinct_raw_alias_pairs`
- kind: caught regression
- PR: #2352

The explanation fallback normalized distinct offered model aliases to one identity and
returned only the first raw pair. It now rejects that ambiguous mapping.
