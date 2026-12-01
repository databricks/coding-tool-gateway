- date: 2026-12-01
- test: Native display lifecycle checks
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

nested host events must use the native test driver, not a plugin hook context that cannot originate them. SDK ui.log is fire-and-forget and drops downstream failures without throwing to the plugin; assert delegation outcomes and notice requests rather than treating those requests as acknowledged delivery.
