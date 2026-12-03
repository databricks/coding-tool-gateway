- date: 2026-12-03
- test: `tests/test_claude_routing.py::test_desktop_model_id_matches_backend_wire_format`
- kind: caught regression
- PR: #1958

The Desktop helper unwrapped supplied Claude aliases, contrary to the hosted non-Claude
scope. Preserve the original Claude ID and anchor that behavior with a literal legacy
alias. The independent test oracle also incorrectly required Claude aliases to be produced
by the non-Claude discovery encoder; the new vector exposed and removed that assumption.
