- date: 2026-12-11
- test: `tests/test_codex_metadata.py::test_manual_selection_delivery_notice_without_model_or_shell`
- kind: change detector
- PR: #2289

The old test made the explicit-off router return a manual-feedback upload that
this path can no longer create. Exercise the real manual model picker instead,
preserving successful, unconfirmed and failed-upload cases. The switch must
finish before upload delivery, and its notice must not start model or shell work.
