- date: 2026-12-09
- test: `tests/test_cowork_startup_study.py`
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2249

A softened native job or a recovered startup must not erase a failed required phase or
the first failed startup from a reliability study. The study verdict requires every
functional phase and complete startup records, preserves recovered-failure counts,
and rejects missing, contradictory or invalid evidence. Terminal outcomes must also
finish successfully after cleanup: successful phase JSON alone can outlive a later
wrapper failure softened by quarantine. Native reliability still
requires the fixed repeated CI campaign.
