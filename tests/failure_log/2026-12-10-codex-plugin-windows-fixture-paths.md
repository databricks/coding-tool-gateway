- date: 2026-12-10
- test: `tests/test_skill_plugins.py::test_rejects_foreign_marketplace_and_preserves_files`, `tests/test_skill_plugins.py::test_rejects_conflicting_registration`, `tests/test_skill_plugins.py::test_resolves_bare_codex_executable`
- kind: test bug
- PR: #2267

Windows treats the POSIX-only executable paths in these fixtures differently, so the foreign-marketplace checks failed before reaching their guards and the resolved path assertion expected the wrong drive. Use absolute paths derived from the test directory.
