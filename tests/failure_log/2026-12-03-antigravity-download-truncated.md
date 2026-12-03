- date: 2026-12-03
- test: `Integration / Full journeys · Antigravity · Linux`
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2069

Run 47195847241 failed before tests started with a truncated Antigravity archive.
Antigravity and VS Code now share a small streaming downloader with three attempts
for transient transport/HTTP errors and 2/4-second backoffs. Package downloads use
uv/npm's built-in retries. Existing checksum/extraction tests remain; local HTTP
tests cover partial-body/digest restart, HTTP 503 recovery/exhaustion and HTTP 404
rejection, without patched transport or clocks. Certificate-specific coverage is a gap.
