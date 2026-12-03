- date: 2026-12-03
- test: unity-gateway CI · staging workspace setup and provider catalog calls (main and PR jobs)
- kind: test bug
- PR: #2034

Since 2026-12-02 the staging workspace `dbc-1bb9e8f5-bf3a.staging.cloud.databricks.com`
intermittently closed new TLS connections during the handshake: `ssl.SSLEOFError: [SSL:
UNEXPECTED_EOF_WHILE_READING]` from `do_handshake`, wrapped in `URLError`. Confirmed
occurrences: Dec 2 10:53 and 22:42 UTC, then a burst Dec 3 02:46–02:58 UTC across `main` and
several PRs. All observed failures were setup/management calls (the model-provider-services
listing and the managed-discovery provider catalog GETs), not inference:
runs 47022377054 (job 143967184944), 47022795703 (job 143968591825), 47023449182 (jobs
143970587127 and 143970586791), 47023445452 (job 143970717147), 46987227893 (job
143844446314), and 46860097507 (job 143401617103).

The listing and catalog helpers made a single attempt, so one dropped handshake failed the
job. The root cause is on the staging ingress/network side and is being escalated separately.
Following the #2008 precedent for narrow transport-only retries, the listing now opts into
the existing `_http_get_bytes` bounded retry, the catalog helper retries only a dropped
handshake (3 attempts, 2s/4s backoff), and UG-owned inference connects (`gateway_proxy.py`,
`mcp_web_search.py`) retry only pre-send connection failures. Assertions and validation are
unchanged, and failures after a request was sent are never retried.
