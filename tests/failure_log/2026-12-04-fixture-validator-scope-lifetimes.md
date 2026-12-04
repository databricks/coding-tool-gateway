- date: 2026-12-04
- test: `tests/test_fixture_isolation.py::test_guard_allows_nested_and_late_outer_fixtures`, `tests/test_fixture_isolation.py::test_guard_reports_scope_leaks_without_repairing_them`
- kind: test bug
- PR: #2071

Per-test snapshots treated active higher-scoped fixture state as a leak, and the
validator inconsistently repaired environment but left leaked Mocks installed.
Check state after the owning scope's finalizers instead. Rebase lower checkpoints
only for actual outer-fixture setup/teardown changes, preserving outer baselines.
The validator now reports without repairing either kind of state, as requested.
Subprocess journeys cover nested scopes, late/parameterized fixtures, deliberate
outer leaks and setup failures/skips without requiring automatic repair.
