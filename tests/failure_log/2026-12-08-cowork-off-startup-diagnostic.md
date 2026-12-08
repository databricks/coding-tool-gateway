- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_empty_profile_startup_is_silent_when_explicitly_off`
- kind: caught regression
- PR: #2235

An empty profile produced a routing startup warning even when the session was explicitly off.
The expected empty hook response instead contained a system message.

Startup now reports unavailable models only when routing was requested. Explicitly disabled
sessions stay quiet and make no authentication or routing calls.
