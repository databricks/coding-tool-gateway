- date: 2026-12-10
- test: `tests/e2e_cuj/test_cuj2_mps_mcp.py::TestCuj2ClaudeSmartRouting::test_cuj_claude_mps_smart_routing_header`, `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_smart_router_preset_routes_first_prompt_then_explicit_native_subagent`
- kind: caught regression
- PR: #2267

CI jobs 148901457181 and 148901457334 on b2ad0db used Claude 2.1.290, which rejected the routing module because its imported ownership helper received the engine interface. Engine-bound filesystem operations now remain in each calling hook module.
