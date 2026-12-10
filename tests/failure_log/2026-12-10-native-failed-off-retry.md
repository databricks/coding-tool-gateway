- date: 2026-12-10
- test: `tests/native_claude/mod_tests/register.test.ts::failed controls do not commit or reuse an observation`
- kind: caught regression
- PR: unpublished

The initial automatic-off implementation reused a failed attempt's event ID. A later successful attempt could therefore retain the earlier attempt's context. Each command now allocates its own ID and shares it only between that command's prepare and commit.
