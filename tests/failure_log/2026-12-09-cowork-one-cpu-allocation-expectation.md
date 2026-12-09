- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_inference_and_file_share_owned_desktop_and_keep_independent_results[gated-startup-failure]`
- kind: change detector
- PR: #2249

The single-CPU candidate deliberately changes the expected native guest allocation while preserving four GB memory and the host requirement of at least four CPUs. Align the failed-startup diagnostic expectation with its one-CPU fixture. Explicit native allocation regressions reject two, three and four CPUs, stale evidence, and changed memory.
