- date: 2026-11-25
- test: `tests/integration/test_ug_configure_copilot_vscode.py::test_vscode_copilot_chat_reads_a_file_on_a_provider_service_model`
- kind: test bug
- PR: #1830

Job 139070650303, artifact 15004680165: the picker dropdown covered an open Language Models editor, but the harness repeatedly tried the blocked editor close and misreported it as already closed. It now dismisses the topmost dropdown once, waits for the changed screen, then closes the editor once; model-selection assertions and existing deadlines remain. Native validation is pending.
