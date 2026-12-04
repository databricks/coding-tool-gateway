- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_configure_preserves_claude_names_and_model_order_and_duplicates`
- kind: caught regression
- PR: #2051

A later schema lookup could establish alias support after an earlier custom service
had already been emitted raw, giving duplicate selections different wire IDs. Resolve
static-list schema capability before transforming any model. The added case fails on
all three profile platforms before the fix and keeps exact order and duplicate assertions.
