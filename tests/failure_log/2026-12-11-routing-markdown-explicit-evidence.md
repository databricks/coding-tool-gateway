- date: 2026-12-11
- test: `tests/test_smart_router_logs_cli.py::test_markdown_list_and_detail_preserve_recorded_text_as_literal_content`
- kind: change detector
- PR: pending

The fixture used the old candidate field as an offered inventory. It now supplies
explicit evidence so the test still checks literal Markdown rendering for candidates.
