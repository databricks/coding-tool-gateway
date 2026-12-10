- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_cli_prompt_skip_preserves_collection_permissions`, `test_native_prompt_exemptions_preserve_collection_permissions`
- kind: caught regression
- PR: #2289

The flag that skips the manual routing-off prompt also suppressed automatic observations. Remove it from the automatic capture gate; evidence and sampling permissions still control collection. The regressions require permitted capture with an empty comment while routing turns off without a prompt.
