- date: 2026-12-10
- test: `tests/integration/test_ug_smart_routing_hooks.py::test_smart_router_skill_turns_codex_subagent_routing_back_on[subagent_orch_v0]`
- kind: caught regression
- PR: #2267

Codex 0.171 sent the namespaced off command as text without a skill input item, so the same-turn guard rejected it. Accept that exact native form only when the active Codex home contains the UG-owned alias with its bundled frontmatter.
