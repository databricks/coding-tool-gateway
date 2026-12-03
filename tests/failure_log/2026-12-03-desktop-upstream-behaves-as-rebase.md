- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_configure_uses_claude_catalog_and_absolute_helper`
- kind: change detector
- PR: #1958

Main added behavesAs metadata for hosted Claude IDs and recognizable provider Claude targets
while this PR was open. Preserve that upstream mapping and rendering through the rebase.
Update complete-profile expectations in component and CUJ checks to include the metadata;
hosted GPT aliases still receive only their own context preference. Custom-service and
provider compatibility comparisons now include the upstream metadata as well.
