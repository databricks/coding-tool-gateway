- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_static_hosted_models_keep_catalog_alias_labels`
- kind: caught regression
- PR: #1958

Restoring the original custom/provider label path must still match static hosted-model
names to catalog-advertised aliases. Keep canonical label matching inside the new hosted
branch only. The regression failed on all three simulated platforms before the fix.
