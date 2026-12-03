- date: 2026-12-03
- test: `tests/test_traffic_ledger.py::test_native_slug_match_must_be_unambiguous`
- kind: test bug
- PR: #2011

The CI ledger recognized Codex's dotted minor-version slug only when the UC
model had a trailing variant such as `-sol`. The native `gpt-5.5` slug for
`system.ai.gpt-5-5` remained unmapped. The alias now accepts an optional
variant, and the existing ambiguity test covers the unsuffixed name.
