- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cli_off_wins_over_delayed_status_initialization`
- kind: caught regression
- PR: #1998

A status request could read the enabled preference, pause, and recreate enabled task
controls after `ug cowork-smart-routing off` saved disabled state and cleared controls.
Status read/write and CLI disable now share the existing Desktop file lock helper, with
the lock file outside the deleted cache. Authentication and validation do not hold the
lock. The regression forces the overlap at the storage boundary and verifies that status
and subsequent child routing remain disabled after the CLI finishes.
