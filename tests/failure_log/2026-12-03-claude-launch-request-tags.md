- date: 2026-12-03
- test: `tests/test_e2e.py::TestClaudeLaunch::test_launch_claude_per_model`
- kind: test bug
- PR: #2046

The launch smoke test referenced an undefined request-tags parser and environment constant, failing before launch. It now reads valid inherited tags through the shared header helper and adds the case ID.
