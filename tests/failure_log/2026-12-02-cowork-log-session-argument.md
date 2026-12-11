- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_cowork_logs_list_and_detail_remain_readable_after_off`
- kind: test bug
- PR: #1997

The new session-isolation assertion accidentally duplicated the --session option while constructing its CLI arguments. Correct the argument prefix; list, detail, no-authentication and other-session assertions remain intact.
