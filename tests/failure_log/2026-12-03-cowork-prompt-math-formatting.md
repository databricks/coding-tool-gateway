- date: 2026-12-03
- test: `tests/test_smart_router_logs_cli.py::test_markdown_logs_do_not_create_latex_delimiters_in_recorded_text`
- kind: caught regression
- PR: #1997

Markdown escaping introduced backslash-parenthesis and backslash-bracket pairs,
which Desktop interpreted as LaTeX delimiters. Parenthesized prompt text appeared
as italic math with collapsed spaces. Literal punctuation now uses character
references, covering parentheses, brackets, dollar signs and recorded backslashes
without introducing math delimiters. Both overview and detail retain the original
text when decoded by the message renderer.
