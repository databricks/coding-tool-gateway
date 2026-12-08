- date: 2026-11-30
- test: Savings native retention fixture
- kind: test bug
- PR: #850

The test driver does not expose the plugin clock API, and test hooks cannot call unlisted capabilities. Read `mock.clock(on).now()` so file ages and existing timer tests share the same clock.
