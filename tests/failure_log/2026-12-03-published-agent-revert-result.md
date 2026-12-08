- date: 2026-12-03
- test: `tests/test_published_agent_config.py::TestAfterPublishedAgentConfig::test_root_revert_removes_everything_then_runs_the_ordinary_restores`
- kind: change detector
- PR: #2011

The published agent revert fixture mocked MCP revert with the old dict return shape. It now returns the named result so those tests continue to exercise published policy behavior.
