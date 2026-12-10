- date: 2026-12-10
- test: `tests/native_claude/mod_tests/register.test.ts`
- kind: test bug
- PR: #2267

The ownership-check fixture initially registered a second `fs.read` handler in tests that already supplied one. Restricting the alias fixture to alias cases preserves the existing record handlers.
