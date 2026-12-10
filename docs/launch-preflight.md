# Skipping the launch gateway probe

Set `UG_SKIP_GATEWAY_PROBE=1` to omit the Unity Gateway access probe on an already
configured `ug <agent>` launch that skips model discovery. Unset it or set it to
`0` to retain the default checks. The value uses the same boolean parsing as other
UG environment gates (`1`, `true`, `yes`, or `on`).

`ug configure`, first-run workspace setup, auto-configuration, and launches that
discover models still probe. Authentication, OAuth refresh, and managed
configuration processing are unchanged. Skipping does not create, refresh, or
clear a saved gateway verification record, and emits no access-check duration.

Claude still discovers a web-search model if its search MCP needs one and none is
saved. Server-side web-search discovery suppression is a separate feature.

This opt-out defers gateway permission, scope, and availability errors to the
agent's first request. PAT and external-bearer tokens also skip the probe, so
their server-side validity is not checked before launch.
