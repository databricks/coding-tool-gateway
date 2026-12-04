- date: 2026-12-04
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_smart_router_preset_routes_first_prompt_then_explicit_native_subagent[subagent_auto_savings_v0-codex]`
- kind: test bug
- PR: #2084

The live Codex logs command completed and displayed populated routing history, but
its generated selected-skill context was recorded as another user-role message.
The native completion reader treated it as a later user prompt and timed out.
It now recognizes only non-client-authored selected-skill instructions wrapped in
skill tags and correlated with the target turn. Ordinary user-message boundaries
remain enforced. Both captured logs attempts replay successfully; offline logs and
usage cases cover the native context shape and negative controls.
