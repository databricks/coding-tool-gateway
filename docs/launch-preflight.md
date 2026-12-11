# Skipping the launch gateway probe

Set `UG_SKIP_GATEWAY_PROBE=1` to omit the Unity Gateway access probe on any
`ug <agent>` launch, including automatic first-run setup. Unset it or set it to
`0` to retain the default checks. The value uses the same boolean parsing as other
UG environment gates (`1`, `true`, `yes`, or `on`).

`ug configure` always probes. Agent launches skip only the probe; required model
discovery still runs. Authentication, OAuth refresh, and managed configuration
processing are unchanged. Skipping does not create, refresh, or clear a saved
gateway verification record, and emits no access-check duration.

Web-search model lookup and cache rules are unchanged. A saved model can still
require a lookup when gateway verification is absent, expired, or ineligible.
Effective server-side web search omits that lookup.

This opt-out defers gateway permission, scope, and availability errors to the
next gateway request, which may be model discovery during setup or launch. PAT and
external-bearer tokens also skip the probe and receive no dedicated server-side
validity check before launch.
