- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_text_only_alias_requires_owned_installed_resource`
- kind: test bug
- PR: #2267

Windows paths in the native plugin fixture were interpolated into TOML without escaping backslashes, so the owned installation failed authorization. Serialize the path as a quoted string, preserving the existing ownership and turn checks.
