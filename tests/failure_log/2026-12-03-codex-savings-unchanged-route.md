- date: 2026-12-03
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_smart_router_preset_routes_first_prompt_then_explicit_native_subagent[subagent_orch_savings_v0_blind_subagent_model-codex]`
- kind: test bug
- PR: #1989

CI run 47187903087 completed both native file tasks, with the routed child and main agent both on GPT-6.1-Sol. The unconditional positive-savings assertion failed even though omitting the estimate for an unchanged model is correct. The journey now uses the matched native model decisions to require an estimate after a model change and its absence otherwise; changed models can also have equal or higher cost. Existing routing, completed-task, native-model and clean-exit assertions remain required.
