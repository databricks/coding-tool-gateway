- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_inference_and_file_share_owned_desktop_and_keep_independent_results[gated-startup-failure]`
- kind: change detector
- PR: #2249

The proposed three-CPU comparison deliberately changes the expected native guest
allocation while preserving four GB memory and host CPU headroom. The cold-failure
diagnostic fixture emitted three CPUs but its assertion still expected four. Align
that expectation with the candidate and keep explicit rejection of a four-CPU
allocation in the native allocation regression.
