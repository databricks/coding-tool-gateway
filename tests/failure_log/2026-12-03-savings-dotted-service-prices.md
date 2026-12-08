- date: 2026-12-03
- test: `tests/test_codex_savings.py::test_launch_reuses_shared_prices_only_for_opted_in_terminal`, `tests/test_claude_smart_routing_v2.py::TestSavingsModelServices::test_prices_routable_and_main_models_by_system_ai_name`
- kind: caught regression
- PR: #1989

The shared service-name resolver dropped qualified names such as
`system.ai.gpt-6.1-sol` because a dot in the model version produced more than
three components. Both existing price-selection tests fail with that input.
Preserve qualified `system.ai` names before checking custom service components.
