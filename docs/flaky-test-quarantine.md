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
- Every CI job that runs pytest downloads the artifact (`Download the quarantine list`, `continue-on-error`)
  to `$RUNNER_TEMP/quarantine/quarantine.json`; the plugin `tests/quarantine.py` reads
  `UG_QUARANTINE_FILE`, else that path, and marks matching cases `skip` with reason
  `quarantined (flaky): <reason>`. Cases are skipped, not deselected, so reports that count cases
  (`scripts/unit_test_times.py`, `tests.live_shard verify`) still see each once.
- `test_id` is the repo-relative path from the repository root plus the pytest node tail,
  whatever the pytest rootdir is, e.g. `tests/integration/test_installation.py::test_x` or
  `tests/test_e2e.py::TestGeminiLaunch::test_launch_gemini_per_model[param]`.

## Coverage

| Suite | Plugin loaded by | List reaches it by |
| --- | --- | --- |
| Unit shards (Linux, Windows) | root `conftest.py` | download step, `UG_QUARANTINE_FILE` exported |
| Agent launch tests (`tests/test_e2e.py`) | root `conftest.py` | download step, default path |
| Claude mod (`tests/native_claude`) | root `conftest.py` | download step, default path |
| Integration (`scripts/run_integration.py`, `live-steps` action and direct lanes) | `tests/integration/conftest.py` | download step; `run_integration.py` forwards `UG_QUARANTINE_FILE` into the isolated pytest |
| CUJs (`tests/e2e_cuj`, `dedicated-cuj`) | `tests/e2e_cuj/conftest.py` | download step, default path |

`run_integration.py` normally fails on any skipped test. It now tolerates skips whose JUnit message
starts with `quarantined (flaky):`; every other skip still fails the run.

Not covered: `harness-latest.yml` and `publish-skills-test.yml` run pytest in separate workflows
that have no `quarantine-list` job, and `integration-advisory.yml` and `fork-integration.yml` call
the integration lanes without one. There the download fails open, so every test runs.

## Recovery lane

The hourly `schedule` run writes an empty list, so quarantined tests still run on `main` and
produce real results in every suite's JUnit (for example the `unit-shard-<OS>-<n>` artifacts). A quarantined test that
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
