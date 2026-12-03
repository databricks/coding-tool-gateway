- date: 2026-12-03
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py::TestCujSmartRouting::test_smart_router_preset_routes_first_prompt_then_explicit_native_subagent`
- kind: caught regression
- PR: #2031

Harness-latest run [46982527612](https://github.com/databricks/unity-gateway/actions/runs/46982527612)
failed for `subagent_orch_v1-codex` and `subagent_orch_v0_blind_subagent_model`
on Claude and Codex. Native children returned the correct file values, but the
tests found no correlated routing decisions. The saved `overload-responses.json`
contains five HTTP 429 `REQUEST_LIMIT_EXCEEDED` responses. That artifact lacks
endpoint paths, so it cannot establish which request produced each rate limit.

The shared routing client immediately abandoned selection on HTTP 429. It now
retries rate limits up to seven times using the existing gateway backoff and remaining
timeout budget. Other failures and exhausted rate limits retain their fallback.
Offline regression coverage reproduces a 429 preventing a later successful
selection on the original code and verifies recovery, retry exhaustion, budget
limits, response cleanup, and per-attempt metrics. The live recorder recognizes a rate-limit attempt only when an identical
request later succeeds; exhausted rate limits still fail. Model, child-completion,
and decision-correlation assertions are preserved. A credentialed harness rerun
is needed to confirm the incident fix.

A [latest-agent rerun](https://github.com/databricks/unity-gateway/actions/runs/47001168569)
passed all three original failures but a different Claude preset exhausted the initial
three-attempt limit (three captured 429 responses). All other 35 selected CUJs and
all other harness jobs passed. The eight-attempt cap now allows the existing capped
backoff to use the original 30-second budget. Exhaustion still fails the live assertions.
