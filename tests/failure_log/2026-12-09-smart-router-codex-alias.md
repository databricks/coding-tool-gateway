- date: 2026-12-09
- test: `tests/test_skills.py::test_reinstall_replaces_changed_bundle_and_skips_unchanged_bundle`
- kind: change detector
- PR: https://github.com/databricks/unity-gateway/pull/2267

The reinstall assertion expected only the canonical skill directory. Codex now also
installs the requested `ug:smart-router` skill alias in `ug-smart-router`, so the
assertion includes both directories. Bundle refresh and unchanged-bundle checks remain.
