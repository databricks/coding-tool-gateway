- date: 2026-12-03
- test: `tests/test_traffic_ledger.py::test_codex_dotted_minor_version_maps_only_to_known_uc_model`
- kind: test bug
- PR: #2021

The CI ledger recognized Codex's dotted minor-version slug only when the UC
model had a trailing variant such as `-sol`. The native `gpt-5.5` slug for
`system.ai.gpt-5-5` remained unmapped. The alias now accepts an optional
variant, and the ledger test covers the unsuffixed name.
