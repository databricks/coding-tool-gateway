- date: 2026-12-05
- test: `tests/test_claude_search_provider.py::test_only_verified_override_suppresses_marked_helpers[project-external]`
- kind: test bug
- PR: #2140

The ownership matrix timed out waiting for a CLI subprocess on Windows in [run 47503192376](https://github.com/databricks/unity-gateway/actions/runs/47503192376/job/145621652793). The matrix now exercises the same CLI and JSON-RPC server in process; separate tests retain subprocess coverage of the generated command and concurrent helpers. The original timeout's underlying process stall was not established.
