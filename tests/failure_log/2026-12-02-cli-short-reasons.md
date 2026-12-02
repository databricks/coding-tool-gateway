- date: 2026-12-02
- test: `tests/test_smart_router_feedback.py::test_cli_reason_toggles_without_capturing_or_uploading`
- kind: change detector
- PR: pending

Short-reason cases failed against the previous 16-character policy. The requested
behavior now accepts any nonblank reason and preserves its exact text. Existing
blank-input and cancellation coverage remains.
