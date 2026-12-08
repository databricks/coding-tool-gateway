- date: 2026-12-03
- test: `tests/test_cli.py::TestAutoConfigureOnFirstRun::test_partial_machine_conflict_backs_off_other_agents_but_rechecks_codex`
- kind: caught regression
- PR: #2011

After a known Codex machine MCP conflict, a recoverable discovery error cleared the
retry record's conflict flag. A later Codex launch could back off and start with the
conflicting machine entry. A direct Codex conflict also lacked a saved flag. Preserve
the flag through discovery failures and policy changes, and block Codex launch until
reconciliation verifies the conflict has been removed. Other agents may continue to
back off. A missing policy copy or empty selector also used to return before checking
the saved conflict; Codex now blocks on those paths, while Claude can continue. A
confirmed policy removal can clear the marker after a strict read verifies that the
Codex machine MCP table is empty. Unreadable or malformed machine settings stay blocked.
