- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_rejected_refresh_updates_generated_controls`
- kind: caught regression
- PR: #2235

After a live profile edit, a rejected validation verdict wrote `0` to a controls file derived
from the refreshed inventory. The native mod and control commands read the generated plugin
identity, so the real session controls could remain on while fallback children were attributed
as routing-on.

Validation now keeps its refreshed cache identity, while rejected verdicts write `0` to the
same stable controls path used by the native mod and control commands. The regression covers
both `/smart-router on` and SessionStart, verifies the refreshed options/provider, disabled
context, and no routed fallback.
