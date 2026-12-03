- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors`
- kind: test bug
- PR: #1957

The fixture picked the first JSON file from configLibrary, which could be the metadata index instead of the generated profile. Select a non-metadata profile before updating its model inventory, preserving both single-model and multiple-model journey assertions.
