- date: 2026-12-05
- test: `scripts/cowork-inference/test-task.ps1 -Capability routing`
- kind: test bug
- PR: #2137

Run 47529627959, job 145703771379 rejected a completed routed child with
`Child transcript differs from resolved model`. In artifact
`cowork-inference-databricks`, `routing-on/session.jsonl` records the completed
receipt for agent `a47014c6f102ecb3f`, selected through the numeric alias for
`system.ai.glm-5-3`. Its `routing-on/child-0.jsonl` reports `glm-5-3-on-sp-v1`.
The normalizer recognized only the GLM 5.3 Flash deployment spelling.

Add the observed GLM 5.3 spelling to the shared explicit-task and routed-child
evidence comparison. Keep the Flash variant distinct and reject unknown deployment
versions. Component regressions cover both consumers; this is a test-harness
correction with no change to product model selection or inference.
