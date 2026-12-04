- date: 2026-12-01
- test: `test_required_e2e_enforces_integration_result`
- kind: change detector
- PR: #1976

Step-local CI clocks require a multiline YAML run block. Extract the block body rather than treating `run:` as a single-line command, and isolate runner environment writes; the complete gate-result truth table is unchanged.
