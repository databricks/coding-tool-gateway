- date: 2026-12-01
- test: `test_routes_when_classifier_takes_longer_than_ten_seconds`
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Cowork used a ten-second classifier deadline although the shared router allows thirty seconds. A real eleven-second HTTP response failed before the fix and routed after it. Match the shared deadline, allow a sixty-second native hook budget, and surface safe selection failures. User Apple Silicon hooks at 10.7 seconds fit a timeout; the local cause remains pending retest.
