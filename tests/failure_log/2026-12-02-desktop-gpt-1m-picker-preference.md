- date: 2026-12-02
- test: `tests/test_desktop_setup.py::test_desktop_keeps_claude_metadata_names_and_gpt_context_hints`
- kind: caught regression
- PR: #1958

Manual Desktop testing showed standard-context and 1M rows for each GPT entry even though
the generated profile listed it once. The existing context-hint test reproduced the missing
`prefer1m` field on all three simulated platforms. The shared profile/MDM renderer now prefers
1M for GPT IDs already carrying `[1m]`. Claude, GPT-OSS, explicit `[200k]` hints and literal
custom-service suffixes retain their settings. Native picker verification is still required.
