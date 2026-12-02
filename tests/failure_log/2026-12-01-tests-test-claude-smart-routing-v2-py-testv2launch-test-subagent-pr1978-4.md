- date: 2026-12-01
- test: `tests/test_claude_smart_routing_v2.py::TestV2Launch::test_subagent_only_launch_skips_first_prompt_routing`
- kind: change detector
- PR: #1978

Claude's mod route/validate commands now name the session token file; the expected argv includes `--token-file`.
