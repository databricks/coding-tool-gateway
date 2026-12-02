- date: 2026-12-02
- test: `tests/test_cli.py::TestAutoConfigureOnFirstRun::test_first_codex_model_service_launch`
- kind: change detector
- PR: #1865

The test patched the removed Codex model-service proxy factory. It now patches the existing subscription relay factory; first-run authentication, policy and launch assertions are unchanged. The separate listener and session-secret coverage was removed with that implementation. Shared relay tests still check per-model credential selection and provider-header stripping.
