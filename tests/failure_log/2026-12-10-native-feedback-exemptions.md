- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_feedback_exemptions_skip_prompt_and_isaac`
- kind: change detector
- PR: unpublished

Omni launch mode exempts the manual form, not automatic observations. The test now distinguishes that behavior from feedback-disabled and explicit collection-skip settings.
