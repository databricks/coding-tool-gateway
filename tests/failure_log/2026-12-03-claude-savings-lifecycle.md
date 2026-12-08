- date: 2026-12-03
- test: `tests/test_claude_smart_routing_v2.py::TestV2Launch::test_restores_model_captured_immediately_before_switch`, `tests/test_claude_smart_routing_v2.py::TestV2Launch::test_subagent_only_launch_skips_first_prompt_routing`, `tests/native_claude/mod_tests/savings.test.ts`
- kind: caught regression
- PR: #2014

The launch checks failed because the parent's estimate reached the child process
and the empty settings value could overwrite a live estimate after `/model`.
The launcher now clears the process value, omits it from settings and restores the
parent on exit. The tool-loop check failed because each completed request saved
and priced its totals; the extra save now runs only after a pending save drains.
