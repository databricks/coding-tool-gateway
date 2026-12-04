- date: 2026-12-03
- test: unity-gateway CI · staging workspace setup and provider catalog calls (main and PR jobs)
- kind: test bug
- PR: #2034

Since 2026-12-02 requests to the staging workspace
`dbc-1bb9e8f5-bf3a.staging.cloud.databricks.com` intermittently failed during TLS
establishment: `ssl.SSLEOFError: [SSL: UNEXPECTED_EOF_WHILE_READING]` from `do_handshake`, wrapped in `URLError`. Confirmed
occurrences: Dec 2 10:53 and 22:42 UTC, then a burst Dec 3 02:46–02:58 UTC across `main` and
several PRs. All observed failures were setup/management calls (the model-provider-services
listing and the managed-discovery provider catalog GETs), not inference:
runs 47022377054 (job 143967184944), 47022795703 (job 143968591825), 47023449182 (jobs
143970587127 and 143970586791), 47023445452 (job 143970717147), 46987227893 (job
143844446314), and 46860097507 (job 143401617103).

The listing and catalog helpers made a single attempt, so one transport failure failed the
job. The failing network component is not established by these client traces.
The listing now opts into the existing bounded GET retry helper. The independent catalog
GET retries only SSL EOF (three attempts with 2s/4s backoff); GET replay is safe even if
an EOF occurred while reading the response. Neither path retries a complete test or task.

UG-owned inference connects (`gateway_proxy.py`, `mcp_web_search.py`) retry only before
application request transmission. The HTTPX relay preserves the existing Gemini early-stream
hook and its 401/403 refresh flow. Web search retries within `HTTPSConnection.connect`, not
around `urlopen`: an SSL EOF alone does not prove that a POST was never sent. Write/read
failures and generic connection resets are not replayed. Native `mcp_proxy.py` remains outside
this change.
