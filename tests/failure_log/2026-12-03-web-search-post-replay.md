- date: 2026-12-03
- test: `tests/test_mcp_web_search.py::TestCallResponsesApiConnectRetry`
- kind: caught regression
- PR: #2034

The proposed SSL EOF retry loop replayed the Responses API POST when reading its response
raised `URLError(SSLEOFError)`. The regression test observed three requests instead of one.
SSL EOF can also occur while writing a POST, before `urlopen` returns a response.

Retries now run only inside HTTPS connection establishment, with three attempts and a
10-second socket timeout for each TCP/TLS phase. The established connection restores the
180-second request timeout. Request-write, response-header, and body-read failures never
restart a POST. Component coverage exercises the real urllib opener and HTTP framing with
controlled network boundaries, including proxy selection/bypass, auth, attempt bounds,
permanent certificate errors and sanitized diagnostics. These checks do not establish live
staging recovery.
