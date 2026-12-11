- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_gateway_wrappers_and_context_hint_preserve_valid_explanation`
- kind: test bug
- PR: #2352

The new readback assertion initially expected `claude-code`, but this caller offers
and persists `claude`. Corrected the fixture expectation to the actual outgoing
contract; production harness identity remains unchanged.
