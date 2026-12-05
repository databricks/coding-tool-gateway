- date: 2026-12-05
- test: Windows Cowork routing-on, run 47455141561 job 145466809503
- kind: pending investigation
- PR: #2120

During validation of PR2120, a second routed child produced a prompt snapshot but
no assistant response before the task deadline. One targeted retry passed. The
first child's answer reached the parent intact; the retained logs had no
child-correlated native inference request/trace ID. The actual stall cause remains
unknown; a successful retry is not a repair.

This diagnostics-only follow-up adds a bounded CI OTLP receiver using Desktop's
existing native tracing configuration. Real exporter/HTTP/artifact and privacy
checks run locally. Native Desktop export and Windows VM reachability must be
validated in CI before claiming the missing request lifecycle is observable.
No task deadline, completion assertion, retry, model pin or product behavior changes.
