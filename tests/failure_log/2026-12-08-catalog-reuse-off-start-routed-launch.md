- date: 2026-12-08
- test: `tests/test_claude_gateway_catalog_reuse.py::test_cli_launch_threads_catalog_to_claude[unmanaged]`, `tests/test_claude_gateway_catalog_reuse.py::test_cli_launch_threads_catalog_to_claude[location]`, `tests/test_claude_gateway_catalog_reuse.py::test_cli_launch_threads_catalog_to_claude[provider]`
- kind: change detector
- PR: #2216

An interactive Claude launch now prepares session routing, so it launches through the
routed launcher (`launch_claude` with `initial_routing=False`) instead of the plain
exec path. That launcher fetches its token through `launch_token` and spawns Claude
through `subprocess_cross_os.popen` before `sys.exit`, while the fixture only stubbed
the plain path's `get_databricks_token`/`exec_or_spawn` entry points, so CI hit a real
databricks CLI lookup (FileNotFoundError). The fixture now stubs the routed launcher's
entry points, and the launch-state mock records before `claude.launch` because the
routed launcher never returns. The catalog threading the test guards is unchanged.
