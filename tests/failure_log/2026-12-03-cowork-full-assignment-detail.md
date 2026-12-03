- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cowork_logs_list_and_detail_remain_readable_after_off`
- kind: caught regression
- PR: #1997

Both the list and detail view used the same 160-character stored preview, so the
detail view could not display the end of a child assignment. New Cowork decision
records retain the full assignment for details while preserving the short list
preview. The existing after-off journey now checks a long multiline assignment's
final instruction in details and its omission from the overview. Older records
remain readable through the preview fallback; CLI history storage is unchanged.
