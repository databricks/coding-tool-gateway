- date: 2026-12-03
- test: Desktop test collection importing `ucode.agents.desktop.setup`
- kind: caught regression
- PR: #2052

Restacking the provider follow-up across the moved schema-capability preflight left
invalid control flow during local conflict resolution. Restored the parent's complete
preflight and reapplied the provider-only conditions and labels. Collection, 2,001
focused checks, Ruff and ty pass; the invalid intermediate head was not pushed.
