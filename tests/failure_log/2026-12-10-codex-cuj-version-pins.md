- date: 2026-12-10
- test: `tests/test_flaky_plan.py::test_cuj_codex_pins_mirror_integration_yml`
- kind: test bug
- PR: #2247

CUJ3's workflow pin differed from the recovery planner and also upgraded unrelated
catalog tests. Move the routed usage journey to its own CUJ file, pin that file in
both workflows, and leave existing catalog journeys on the requested Codex version.
