- date: 2026-11-30
- test: Cowork explicit-model evidence
- kind: test bug
- PR: #1958

Existing GLM service returned `glm-5.3-flash` for `system.ai.glm-5-3-flash` in a successful real Messages tool call. Native evidence now normalizes dots between version digits; different versions, variants, missing identities and Claude fallback still fail.
