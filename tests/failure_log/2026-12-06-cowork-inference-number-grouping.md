- date: 2026-12-06
- test: `tests/test_macos_cowork_harness.py::test_inference_response_accepts_only_the_completed_expected_number`
- kind: test bug
- PR: #2176

Main [run 47702452918](https://github.com/databricks/unity-gateway/actions/runs/47702452918/job/146249420060)
failed the macOS Anthropic MPS skill lane during its initial inference bootstrap.
The captured final UI contained `Claude responded: 48,213` and
`Claude finished the response`, but the probe required the ungrouped `48213` label.
The actual skill task had not started.

Accept exactly `48213` or `48,213` while still requiring response completion.
The Windows inference bootstrap uses the same prompt and label assumption, so its
answer check accepts the same two forms. Other values, malformed grouping, echoed
prompts, extra prose and unfinished responses remain failures. Model, VM readiness,
API-error checks, deadlines and capability task assertions are unchanged.

Replaying the captured UI reproduces the original rejection and passes the new check.
Pure Python and PowerShell cases cover both representations and negative controls.
Native Windows/macOS validation is provided separately by CI; Linux cannot run Desktop.
No README changes or monkey patch tests were added.
