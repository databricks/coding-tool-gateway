- date: 2026-11-25
- test: `tests/test_repro_custom_oauth_storm.py::test_killed_helper_releases_lock_for_next_login`
- kind: test bug
- PR: #1830

terminated after 0.5 s before browser startup on Windows; now terminates only after the lock holder opens the browser
