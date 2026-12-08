- date: 2026-12-01
- test: `tests/integration/test_ug_configure_copilot_vscode.py::test_vscode_copilot_chat_lists_the_new_models_after_reconfigure`
- kind: test bug
- PR: #1970

Failed on Windows in 3 of the last 20 runs with VS Code's GitHub sign-in dialog in the reopened window (jobs 142235788583, 142268332170, 142329712421 in runs 46526894570, 46536380126, 46554401683). The test sent its prompt once ug's extension had put the model in the chat, before the Copilot session had its own copy of it; the session drops the extension's model id and asks for a sign-in. The reopened window now picks the model's row from the picker, which the session lists only once it has the copy.
