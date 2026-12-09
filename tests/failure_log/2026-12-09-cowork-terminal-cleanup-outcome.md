- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_terminal_cleanup_failure_cannot_leave_a_passing_wrapper_result`
- kind: caught regression
- PR: #2249

Review found that a Cowork phase could write a passing `result.json`, then Terminal cleanup could
fail while the workflow step was softened by quarantine. A study reader that checked only the
phase report and native job conclusion could accept that run. The Terminal wrapper now writes a
pending base-level `terminal-outcome-<capability>.json` before launch, then records its final pass
verdict only after child cleanup and guest-boot observer shutdown. The outcome includes its
capability selector, pass bit, and completeness bit. The study reader must require complete,
passing outcomes for `inference-file`, `skill-routing-on`, `routing-off`, and `mcp`, as well as
its existing native reports and workflow success check.
