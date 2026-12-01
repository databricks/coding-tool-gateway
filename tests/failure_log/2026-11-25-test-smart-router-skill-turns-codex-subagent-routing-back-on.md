- date: 2026-11-25
- test: `tests/integration/test_ug_smart_routing_hooks.py::test_smart_router_skill_turns_codex_subagent_routing_back_on[routing-only]` diagnostic capture
- kind: test bug
- PR: #1830

In job 138983712037 validation timed out, but teardown deleted its session log without saving timing details. Terminal artifacts now retain redacted, allowlisted validation records before cleanup. Polly identified that initial profiling affected every probe and that diagnostic details were displayed in the user-facing reason; request-scoped transport tracing and a separate hidden diagnostic field preserve evidence without either effect. The timeout's cause remains under investigation.
