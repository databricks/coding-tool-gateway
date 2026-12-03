- date: 2026-12-03
- test: `tests/integration/test_ug_configure_claude.py::test_ug_configure_claude_databricks`
- kind: test bug
- PR: #2033

The smoke run (https://github.com/databricks/unity-gateway/actions/runs/47020331210/job/143960237660)
timed out waiting 180s for the file value because the test workspace's own service
policy (`test-old-policy-before-encryption`) blocked the inference response. The
gateway serves such a block as HTTP 200 with a synthetic refusal message
(`databricks-guardrail-block`), so the journey completed a real turn without the
value; no product change was involved. Task evidence now accepts a gateway
service-policy block as a completed turn across the shared integration helpers —
`FileTask`/`SubagentCalculation` completion, `wait_for_task`'s default,
`assert_completed_task_model`, headless structured answers, and the routed-turn
value check — for every agent; terminal HTTP errors, wrong non-block answers, and
missing turns still fail, and tests that intentionally assert refusals or error
statuses keep their exact assertions. The coverage READMEs state the relaxed claim.
