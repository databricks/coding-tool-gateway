- date: 2026-12-02
- test: `tests/test_ci_live_contract.py::test_required_rollup_fails_closed`
- kind: change detector
- PR: #2017

The draft-rollup fix intentionally changed job scheduling, but this test pinned the old exact YAML condition. Assert that the required job runs for ready PRs and merge groups by evaluating its actual condition. Preserve the full security-gate, agent and integration result matrix and its shell exit-status assertions. Draft scheduling is checked separately in the same module using the existing condition evaluator.
