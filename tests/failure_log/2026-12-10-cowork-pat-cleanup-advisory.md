- date: 2026-12-10
- test: Cowork Desktop PAT cleanup status
- kind: test bug
- PR: #2249

Transient token-revocation network failures made the cleanup step fail an otherwise completed
Desktop routing journey. The three Cowork callers now retain their bounded revocation attempts
and expose a separate sanitized advisory status; cleanup uncertainty no longer changes the
functional task result. The report requires a `status_saved=true` output from the current revoke
step, so failed status writes or missing output cannot reuse an older confirmed file. Duplicate
JSON keys are rejected as unknown.
