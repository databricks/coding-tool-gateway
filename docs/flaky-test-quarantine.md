# Flaky-test quarantine

A quarantined test is skipped in normal CI so a known-flaky case stops blocking merges. An
automation owns the list: it quarantines a test that fails in at least 2 of the last 10 completed
`main` CI runs (threshold 2/10). This document describes the mechanism and how to edit the list by hand.

## How it works

- The list lives in `rohit.default.unity_gateway_quarantined_tests`
  (workspace `eng-ml-inference-team-us-east-1`). CI reads rows with `repo = <this repo>` and
  `active = true`.
- The `quarantine-list` job in `.github/workflows/ci.yml` runs `scripts/quarantine_fetch.py` once per
  run and uploads the `quarantine-list` artifact. It is a job of its own so the unit shards, which run
  PR code, never hold credentials. It reuses the `UCODE_TEST_WORKSPACE` and `DATABRICKS_BEARER`
  secrets that the integration tests use. With no secrets (fork PRs) or on any error it writes an
  empty list and CI runs every test (fail open).
- Each unit shard downloads the file and sets `UG_QUARANTINE_FILE`; `tests/quarantine.py` marks
  matching cases `skip` with reason `quarantined (flaky): <reason>`. They are skipped, not
  deselected, so `scripts/unit_test_times.py` still sees every collected case once.
- `test_id` is the repo-relative path plus the pytest node tail, for example
  `tests/test_cowork_routing.py::TestRoutes::test_case[param]`.
- Scope: unit tests only (the root `conftest.py` path). Integration and CUJ suites run with their
  own conftest root and fail on skips, so a `test_id` outside `tests/` unit files has no effect.

## Recovery lane

The hourly `schedule` run writes an empty list, so quarantined tests still run on `main` and
produce real results in the `unit-shard-<OS>-<n>` artifacts (`junit.xml`). A quarantined test that
fails there turns that scheduled run red like any other failure; the automation reads these results
to decide when to un-quarantine. Push, pull_request and merge_group runs apply the skips.

## Manual edits

```sql
-- Quarantine
INSERT INTO rohit.default.unity_gateway_quarantined_tests
  (repo, branch, test_id, active, quarantined_at, reason, last_evaluated_at, updated_by)
VALUES ('databricks/unity-gateway', 'main', 'tests/test_x.py::TestY::test_z', true,
        current_timestamp(), 'manual: <why>', current_timestamp(), '<your-name>');

-- Un-quarantine
UPDATE rohit.default.unity_gateway_quarantined_tests
SET active = false, unquarantined_at = current_timestamp(), updated_by = '<your-name>'
WHERE repo = 'databricks/unity-gateway' AND test_id = 'tests/test_x.py::TestY::test_z';
```

The identity behind `DATABRICKS_BEARER` needs `USE CATALOG` on `rohit`, `USE SCHEMA` on `rohit.default`
and `SELECT` on the table; the automation also needs `MODIFY`. The table name is set once, in the
`QUARANTINE_TABLE` env of the `quarantine-list` job in `.github/workflows/ci.yml`.
