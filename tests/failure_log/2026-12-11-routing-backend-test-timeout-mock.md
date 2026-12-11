- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_backend_candidate_partition_reaches_saved_claude_logs_and_detail`
- kind: test bug
- PR: pending

The mocked `urlopen` accepted a positional timeout, but production passes `timeout` by
keyword. The mock now accepts keyword arguments so it reaches the routing response.
