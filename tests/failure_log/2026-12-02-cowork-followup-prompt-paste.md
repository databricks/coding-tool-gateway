- date: 2026-12-02
- test: macOS Cowork Smart Routing off follow-up, run 46889725771
- kind: test bug
- PR: #1998

Desktop successfully disabled routing, launched an unrouted Sonnet child, and
returned the exact new hidden-file value in the same native session. System Events
keystroke entry changed `Agent or Task` to `Agent. orTask`; exact prompt matching
therefore never located the completed follow-up and timed out. Paste full inference
prompts through the native clipboard, retaining real keystrokes for short slash
commands so Desktop's command picker still activates. Exact prompt, file, child,
model and disabled-routing assertions remain intact.
