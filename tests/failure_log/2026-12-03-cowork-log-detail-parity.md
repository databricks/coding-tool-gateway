- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cowork_logs_list_and_detail_remain_readable_after_off`
- kind: caught regression
- PR: #1997

The after-off log journey failed the updated parity requirement because Desktop
details displayed the complete assignment. Details now use the stored bounded
preview, matching Claude Code. Existing assertions retain readable history after
off, session isolation, model and rationale output, and no authentication.
