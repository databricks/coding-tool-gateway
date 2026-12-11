- date: 2026-12-11
- test: `tests/native_claude/test_mod.py::test_off_uses_existing_cli_feedback_exemption`
- kind: caught regression
- PR: #2289

Restoring the existing CLI exposed its reason requirement during native `/smart-router off`: Claude 2.1.325 returned the CLI's exit code 2 when the launch had no prompt exemption. The native control subprocess now sets the existing prompt-only exemption for reasonless off. Real native/CLI coverage checks persisted and live routing plus unchanged session feedback settings; the CLI retains its original validation and does not collect observations.
