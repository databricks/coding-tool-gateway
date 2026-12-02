- date: 2026-12-02
- test: `tests/test_agent_codex.py::TestCodexManagedConfig::test_providerless_relay_retries_listener_cleanup_after_config_write`, `tests/test_cli.py::TestOtelProxyCommand::test_relay_port_also_starts_the_codex_relay_proxy`
- kind: change detector
- PR: #1985

Desktop now uses the existing subscription relay without a credential exporter. The old unsupported-exporter fallback no longer exists, so cleanup retry is exercised while removing the relay configuration. The direct-provider service test now expects the explicit absent model-service lookup callback. Credential-export and parser-probe tests were replaced by reconfiguration coverage that removes the old exporter while preserving unrelated settings; model routing remains covered by the shared relay tests.
