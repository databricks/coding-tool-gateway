- date: 2026-12-03
- test: `tests/test_managed_config.py::TestManagedConfigAbsenceConfirmation::test_published_marker_normalizes_the_workspace`
- kind: change detector
- PR: #2011

The old test treated a matching published-policy marker plus a missing saved copy
as confirmed policy removal. A managed run writes that marker only after publishing
a policy, so a missing copy means it was lost or became unreadable. The corrected
behavior preserves managed MCP registrations; the test now checks the launch read
and absence decision for that state.
