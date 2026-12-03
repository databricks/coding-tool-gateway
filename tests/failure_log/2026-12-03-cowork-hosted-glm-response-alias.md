- date: 2026-12-03
- test: `tests/test_cowork_session_evidence.py::test_completed_tool_task_requires_requested_response_model`
- kind: test bug
- PR: #1958

Native macOS run 47115758501 selected GLM 5.3 Flash, completed inference and the correlated
file read, but the verifier rejected its actual response ID, `glm-5-3-flash-on-sp-v1`.
Accept that exact deployment spelling as GLM 5.3 Flash, without stripping arbitrary
deployment suffixes. Regression cases reject a different variant, an unknown deployment
version, and using this response for a GPT request. Re-evaluate the original native
transcript with the updated verifier; retain the original failed result as evidence.
