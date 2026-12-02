- date: 2026-12-01
- test: `tests/test_ci_time_budgets.py::test_every_enforced_nonshard_budget_cites_samples_and_headroom`
- kind: caught regression
- PR: #1966

Restoring the 2.1.325 lane added a budget entry without its `_job_calibration` audit, so both unit-shard calibration contracts failed with `KeyError: 'ci/claude-mod/Claude mod · 2.1.325'`; the entry now cites the three measured runs of the shipped setup step and excludes the serialized-setup samples.
