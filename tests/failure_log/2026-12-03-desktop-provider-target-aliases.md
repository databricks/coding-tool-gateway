- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_messages_provider_targets_use_desktop_aliases_without_changing_source`
- kind: caught regression
- PR: pending (AIGTWY-5758 provider follow-up)

Opaque Messages-compatible provider target IDs were passed through with vendor words that Desktop rejects. The resolver now emits numeric aliases after verifying workspace support. Exact literal target bytes, provider headers, Claude metadata and reconfigure are asserted across supported provider types.
