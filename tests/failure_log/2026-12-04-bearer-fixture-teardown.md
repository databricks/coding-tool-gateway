- date: 2026-12-04
- test: `tests/test_fixture_isolation.py::test_bearer_fixtures_restore_inherited_environment`
- kind: test bug
- PR: #2071

Three PAT/auth-token fixtures restored an inherited bearer before test monkeypatch
teardown deleted it. Subprocess checks against the original fixtures fail for
both empty and set inherited values. A shared opt-in fixture records the baseline
in the same monkeypatch stack and removes direct product writes before restoration.
The fourth configure fixture uses that same helper to avoid introducing the hazard
when its tests start replacing the bearer. Regression cases check actual pytest
teardown for all four consumers with absent, empty and set inherited values.

A root pytest hook now checks all environment keys and new application Mock
attributes after teardown, with subprocess meta-tests for unrelated keys/symbols.
It exposed direct product writes that the selector fixture never recorded when
keys were initially absent. Seed-and-delete records those baselines; additional
observed launch/telemetry keys are isolated, and Cowork's PAT test uses the shared
bearer fixture. The guard reports names only and restores leaked environment
before failing, so errors do not contaminate following tests.
