- date: 2026-11-30
- test: `test_auto_launch_respects_managed_policy_with_session_aliases` and `test_installed_static_auto_row_enters_auto_with_the_auto_version`
- kind: caught regression
- PR: #850

Moving controls into the launch directory exposed a background write racing cleanup. A publication lock closes before directory cleanup; network work stays outside the lock.
