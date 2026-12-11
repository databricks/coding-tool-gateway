- date: 2026-11-25
- test: Antigravity Gemini MPS header timeout
- kind: pending investigation
- PR: #1830

Job 139255579171, artifact 15030650248: local proxy requests `cfcd5a3cb442` and `604cb322193d` completed sending upstream at 13:57:19.503 and 13:59:44.596 UTC, then received no recorded headers before the next requests began about 64 seconds after acceptance. Run 45729837917 job 139609055461 (artifact 15076830939) reported another timeout after 97.57 seconds. Local proxy request `963dff74d629` finished sending in 207 ms and received HTTP 200 headers after 67.364 seconds, following the next request's start at 64.005 seconds; the first client then disconnected. Two later requests received 200 headers after 19.143 and 13.637 seconds. These are local proxy IDs, not gateway IDs. The launcher, proxy and test match main, and the streaming request uses the proxy's own HTTP client rather than the changed Smart Router `_HTTP_TRACE` path. Whether the gateway, service or network path delayed the headers is unknown. The Pi timeout has no comparable request trace and cannot yet be linked.
