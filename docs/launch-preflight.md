# Skipping the launch gateway probe

Set `UG_SKIP_GATEWAY_PROBE=1` to omit the Unity Gateway access probe on any
`ug <agent>` launch preflight that skips model discovery. Unset it or set it to
`0` to retain the default checks. The value uses the same boolean parsing as other
UG environment gates (`1`, `true`, `yes`, or `on`).

`ug configure` and launch preflights that discover models still probe. Setup status
does not override this rule: initial workspace setup currently discovers models
and still probes. Authentication, OAuth refresh, and managed
configuration processing are unchanged. Skipping does not create, refresh, or
clear a saved gateway verification record, and emits no access-check duration.

Claude still discovers a web-search model if its search MCP needs one and none is
saved. Effective server-side web search omits that lookup.

This opt-out defers gateway permission, scope, and availability errors to the
agent's first request. PAT and external-bearer tokens also skip the probe, so
their server-side validity is not checked before launch.
