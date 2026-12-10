- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_text_only_alias_requires_owned_installed_resource`
- kind: test bug
- PR: #2267

The new test set the feedback environment after creating the router, which had already captured the old setting. Construct the router after setting the test environment.
