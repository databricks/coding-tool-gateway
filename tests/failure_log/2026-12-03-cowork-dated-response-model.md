- date: 2026-12-03
- test: `tests/test_cowork_session_evidence.py::test_completed_tool_task_requires_requested_response_model`
- kind: test bug
- PR: #1958

Correct native Claude responses failed when the requested service omitted the provider's
trailing release date. Normalize only a trailing eight-digit date on Claude identities;
keep family/version checks intact. Regression cases also reject a different dated Claude
version and mixed correct/wrong or missing real response identities.
