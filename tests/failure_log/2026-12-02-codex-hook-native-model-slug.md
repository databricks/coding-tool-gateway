- date: 2026-12-02
- test: `tests/integration/test_ug_smart_routing_hooks.py::test_smart_routing_codex_route_subagent_hook`
- kind: test bug
- PR: #1957

Linux and Windows hook journeys rejected the router's `gpt-6.1-sol` model because the expected set used `gpt-6-1-sol`. Codex 0.172.0's bundled catalog confirms the dotted slug; the existing routing mapper and generated catalog already use it. Correct the independent integration expectation and extend the existing mapper test with the three managed fixture models, preserving all hook and audit assertions.
