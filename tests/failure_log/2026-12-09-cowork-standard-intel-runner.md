- date: 2026-12-09
- test: `tests/test_integration_contract.py::test_macos_cowork_matrix_keeps_inference_before_each_isolated_capability`
- kind: test bug
- PR: #2249

A fixed five-attempt macOS 15 batch reproduced Claude Desktop's internal 60-second
readiness failure before file/tool work, after the existing arithmetic task passed.
Fewer app launches and earlier full-readiness checks do not eliminate that native failure.
Select GitHub's published standard macos-26-intel image while preserving the signed
Desktop 4 pin, resources and strict cold, skill, routing and VM assertions. The contract
checks this runner selection; only fresh native runs can establish its behavior.
