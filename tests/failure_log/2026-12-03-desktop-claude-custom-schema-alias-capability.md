- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_custom_desktop_encoding_requires_workspace_alias_support`, `tests/test_desktop_mdm.py::test_mdm_preserves_static_custom_alias_selection`, `tests/test_desktop_mdm_windows.py::test_windows_mdm_preserves_static_custom_alias_selection`
- kind: caught regression
- PR: #2051

A static custom service containing `claude` stayed raw when its schema was the only
source advertising aliases. The legacy discovery-name helper left the FQN unchanged,
which incorrectly skipped the schema capability lookup. Probe raw custom FQNs regardless
of vendor words. Five profile/MDM cases failed before the fix. Static selection remains
unchanged when a schema advertises an unselected sibling, and absent support retains raw IDs.
