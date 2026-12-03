- date: 2026-12-02
- test: `tests/test_desktop_setup.py::test_desktop_migrates_only_hosted_non_claude_models`
- kind: caught regression
- PR: #1958

Reconfigure encoded raw custom services and provider targets even when discovery advertised no
aliases. The regression reproduced across all three simulated platforms before the fix.
Desktop now encodes only non-Claude `system.ai.*` models outside provider catalogs; custom and
provider routing IDs stay as supplied on repeated configure, including in MDM policy. Hosted
GPT context hints and the single-1M picker preference remain. The independent native-runner
oracle also normalizes hosted numeric GPT IDs before adding the outer hint.
