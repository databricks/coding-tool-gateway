- date: 2026-12-02
- test: Cowork desktop tasks · Staging Anthropic MPS · Inference and skill · Revoke the Desktop PAT
- kind: test bug
- PR: #2008

Run 46860097507 (job 143401617103) failed at the Windows cleanup step when `desktop-pat.py`'s
`token/delete` request raised `URLError` for an SSL `UNEXPECTED_EOF_WHILE_READING` handshake
failure. Run 46841101805 (job 143321695748) failed at the same step when `bearer-token.py`, run
through `DATABRICKS_BEARER_COMMAND` for the revoke's bearer, failed while sending its OIDC
request. Neither script retried a dropped connection. Both now retry `URLError` up to three
attempts and still raise `HTTPError`, except that a retried revoke treats a token that is
already gone as revoked.
