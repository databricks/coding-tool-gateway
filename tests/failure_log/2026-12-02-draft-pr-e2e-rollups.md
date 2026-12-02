- date: 2026-12-02
- test: `tests/test_integration_contract.py::test_e2e_rollups_follow_intentional_draft_skips`
- kind: test bug
- PR: #1998

Draft PR runs 46967073994 and 46967163097 skipped their agent and integration jobs as intended, but `All agent tests` still required `RESULT=success` and failed on `skipped`; the required `e2e` rollup repeated the failure. The same job conditions on main reproduce the problem in the scheduling regression. Both rollups now share the intentional draft exclusion. Ready PRs still require successful execution and complete launch-shard coverage; security failures, cancellation, scheduled runs and merge-group behavior retain their existing checks.
