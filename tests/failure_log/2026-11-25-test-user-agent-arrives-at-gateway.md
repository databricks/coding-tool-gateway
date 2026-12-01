- date: 2026-11-25
- test: `tests/test_e2e_user_agent.py::TestOpencodeUserAgent::test_user_agent_arrives_at_gateway`
- kind: test bug
- PR: #1830

Fresh OpenCode config triggered an npm plugin/SDK install inside the 20 s wire-request window; dependencies are prepared once per test session, and the real agent stops when the target request is captured. A later local load run exposed the fixture's 2 s cached version probe returning unknown (1 of 30 uncached probes); npm installs now use their package metadata. After this adjustment, 50 wire checks passed under the full xdist suite.
