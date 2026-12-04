- date: 2026-12-04
- test: `tests/test_codex_smart_routing_v2.py::test_codex_session_routing_under_the_auto_version`, `tests/test_cli.py::TestConfigureScopeFlags`, `tests/test_databricks.py::TestInstallDatabricksCli`
- kind: test bug
- PR: #2071

The generic guard caught savings written after an initially absent flag was
removed without recording a baseline, and Windows CLI bootstrap changing PATH.
Record savings in selector isolation. Configure-scope tests stub the external CLI
installer; installer tests retain the real path refresh and record their own PATH
baseline through the shared monkeypatch stack. The guard remains unchanged.
