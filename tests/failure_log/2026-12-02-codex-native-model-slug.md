- date: 2026-12-02
- test: `tests/integration/test_ug_smart_routing_hooks.py::test_smart_routing_codex_route_subagent_hook`
- kind: test bug
- PR: #1982

The live hook returned the native `gpt-6.1-sol` slug on Linux and Windows, but
the assertion expected the gateway service spelling `gpt-6-1-sol`. The existing
catalog test also verifies the dotted native alias. Correct that expectation;
keep the offered-model restriction and all decision, task, and audit assertions.
