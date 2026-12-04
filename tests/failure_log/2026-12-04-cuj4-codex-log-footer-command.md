- date: 2026-12-04
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_smart_router_preset_routes_first_prompt_then_explicit_native_subagent[subagent_auto_savings_v0-codex]`
- kind: test bug
- PR: #2084

The live command and native completion succeeded, but unanchored command extraction
matched the later "Show one: $smart-router logs --id <ID>" footer instead of the
submitted command. The display predicate now anchors a complete command line,
accepting the native prompt glyph or a plain command. Footer hints cannot shadow
the current input, and an echoed later command still rejects stale output.
