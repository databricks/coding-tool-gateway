- date: 2026-12-03
- test: `tests/test_desktop_mdm_windows.py::test_windows_mdm_preserves_static_custom_alias_selection`
- kind: change detector
- PR: pending (AIGTWY-5758 custom-service follow-up)

MDM intentionally follows the Desktop-only custom-service migration. Expected numeric
IDs when alias support is advertised, full FQN labels, and unchanged raw IDs otherwise.
Added vendor-containing custom names; retained hosted GPT context metadata assertions.
