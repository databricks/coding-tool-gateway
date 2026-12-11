- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_invalid_backend_candidate_metadata_does_not_break_routing`
- kind: test bug
- PR: pending

The mocked `urlopen` accepted a positional timeout, but production passes `timeout` by
keyword. The mock now accepts keyword arguments so the invalid-metadata fallback is tested.
