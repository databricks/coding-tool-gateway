- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_generated_custom_profile_keeps_cowork_claude_routes`, `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors`
- kind: caught regression
- PR: #2051

Numeric Desktop aliases hid custom Claude service names from Cowork's hosted-only
eligibility decoder. Custom-only profiles could not enable Smart Routing, and mixed
profiles silently omitted custom Claude routes. Decode custom aliases only for the
eligibility check while preserving encoded request IDs. Six generated-profile and
public-command cases failed before the fix; hosted-only controls still passed.
