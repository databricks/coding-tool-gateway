- date: 2026-12-08
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[auto-validation.test.ts]`, `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[register.test.ts]`, `tests/native_claude/test_mod.py::test_auto_validation_native_confirmations[auto-during-feedback-submit]`
- kind: change detector
- PR: #2216

The Claude mod's session-control writes now run `python -m ucode.smart_routing.session_toggle
claude on|off` instead of the `ucode.cli claude --enable/disable-smart-routing` flags, so every
mock and probe keyed on `--disable-smart-routing` stopped seeing the off toggle and the session
env file was never updated. The matchers now key on the module name plus the exact `on`/`off`
action word. `Array.prototype.includes` cannot match the module element
`ucode.smart_routing.session_toggle` as a substring, so the matchers use
`argv.some(arg => arg.includes('session_toggle'))`; the PR's own `on` line had this bug and
never fired. The off-writing semantics the mocks simulate (feedback gate, three-key off state)
are unchanged.
