- date: 2026-12-01
- test: Native savings first-OFF-response/resume fixture
- kind: caught regression
- PR: #850

An excluded first response left no routed usage entry, so resume lost child attribution. Session-scoped routing identities now survive independently of token totals and display labels, without replacing native resumed models.
