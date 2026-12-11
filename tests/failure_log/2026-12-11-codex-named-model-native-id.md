- date: 2026-12-11
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_named_subagent_model_is_kept_and_not_routed[codex-luna]`
- kind: test bug
- PR: pending

In [harness-latest run 48886382387](https://github.com/databricks/unity-gateway/actions/runs/48886382387),
both attempts asked Codex 0.177.1 to spawn with `model: "luna"`. The native transcript
records `Unknown model` and lists `system.ai.gpt-6-luna` as available; no child started,
so the completion check timed out after 300 seconds. Request the offered full model ID
instead of relying on the leader to translate the family shorthand. Claude retains its
supported `sonnet` alias. Child/parent completion, served-model and no-routing assertions
remain intact. The existing offline completion regression now covers the full ID as well
as the family matcher, with its incomplete/missing/wrong-model child controls preserved.
Production behavior is unchanged. Live spawning requires a fresh CI run.
