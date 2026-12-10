- date: 2026-12-10
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #2235

After an earlier `NativeControl` status set native routing disabled, Python could recover and
return a valid `NativeRoute` selection. The native route handler discarded that selection before
refreshing control state, so `agent.spawn` used the default model. The handler now checks the
current status after a valid selection only when native state is disabled. A small generation
fence prevents a delayed status response from overwriting a newer control action. Component cases
cover recovery, recovery that remains disabled, off while the route response is pending, and off
after a recovery status has captured `enabled: true` but before that status returns.
