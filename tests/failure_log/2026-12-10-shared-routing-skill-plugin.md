- date: 2026-12-10
- test: `tests/test_claude_smart_routing_v2.py::TestSubagentRouting`, `tests/test_claude_windows_smart_routing.py::test_windows_subagent_routing_uses_native_binary_without_unix_imports`
- kind: change detector
- PR: #2267

Claude now loads bundled skills from the existing routing and agent plugin,
renamed ug, instead of a second skill-only plugin. Launcher and native fixtures
verify one shared plugin contains hooks, agent roles, and original skill bundles;
namespace assertions follow ug while retaining ownership and off/on guards.
