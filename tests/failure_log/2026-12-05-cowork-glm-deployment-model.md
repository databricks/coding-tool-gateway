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

Normalize a trailing `-on-<pool>-v<N>` deployment suffix generically in the shared
explicit-task and routed-alias comparison, including the repository's `-colo` and
`:<revision>` spellings. This also supports deployments of other models, such as
Kimi, without per-model entries. Deployment version changes are intentionally
accepted: earlier tests rejecting an otherwise matching `-v2` suffix pinned
strictness that is no longer intended. Different base models and variants still
mismatch. Component regressions cover both consumers; product model selection
and inference are unchanged.
