- date: 2026-12-03
- test: `tests/e2e_cuj/test_cuj3_models.py::TestCatalogDiscovery::test_catalog_discovery_claude_picker_preserves_default`
- kind: change detector
- PR: #2051

Live CI found that CUJ3 still expected legacy discovery IDs in Desktop's profile after
custom services intentionally moved to numeric aliases. Use the shared independent
Desktop wire oracle for those names. Keep exact full-profile equality, full-FQN labels,
and the existing legacy CLI catalog/picker assertions.
