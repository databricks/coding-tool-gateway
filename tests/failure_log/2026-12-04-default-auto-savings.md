- date: 2026-12-04
- test: `tests/test_smart_routing_config.py::test_enabled_version_selects_shared_preset_over_legacy_flags`
- kind: change detector
- PR: #2077

The requested default change enables savings for both agents. Eight legacy-flag
precedence cases still expected the previous savings-off default. Their expected
preset now includes savings; explicit-version, environment restoration and routing
off assertions remain intact. Configure/CLI default expectations were updated too.
