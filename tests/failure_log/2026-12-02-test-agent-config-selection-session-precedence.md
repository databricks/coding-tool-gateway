- date: 2026-12-02
- test: `tests/test_smart_routing_config.py::test_agent_config_selection_and_session_precedence[claude-1]`
- kind: change detector
- PR: pending

The test expected the runtime flag to remain off in the Claude orchestration preset. The preset now enables it alongside orchestration; the expected value follows the agent's orchestration setting.
