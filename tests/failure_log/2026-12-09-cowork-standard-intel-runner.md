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


Superseded: macOS 26 reached full guest readiness in its first attempt but failed the
native folder dialog. Later launch diagnostics found Terminal not finishing launch and
no command execution receipt despite one active display and an active console session.
The candidate returns to macOS 15 and tests the native four-CPU preference separately;
macOS 26 is not claimed as a verified remedy.

The four-CPU comparison later lost hosted-runner communication twice during the
shared journey. The cause is unknown. The next bounded candidate requests three
guest CPUs on a host with at least four CPUs, with exact native allocation proof;
it does not establish a physical CPU reservation or a proven runner-loss cause.
