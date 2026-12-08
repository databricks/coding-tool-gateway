- date: 2026-11-25
- test: `tests/e2e_cuj/test_cuj7_model_discovery.py::TestUnmanagedModelDiscovery::test_ug_codex_saved_provider_smart_routing`
- kind: pending investigation
- PR: #1830

Scheduled main job 138983448102 at 04:43 UTC (request ID `89fa0c5f-e450-4f36-9595-2a5d00bae78b`), #1818 job 139098575458 at 09:15:49 UTC (request ID `b2192f1d-1165-4c34-9181-f4d05e3c0227`), and #1830 job 139169627278 at 11:26:03 UTC (artifact 15017067068; request ID `aa691765-c2cb-4e5a-8da3-84c4f924fcaf`) received HTTP 400 wrapping `Smart Router returned HTTP 422` for router `m2-r315-quality-20260929` with one `gpt-6-luna`/`codex` option. Main job 139096214920 passed the same recipe and option at 09:12:14 UTC (artifact 15007730984). The backend validation cause is unknown. Failure diagnostics now list every recorded selection request with timestamp, prompt digest and length, response status and safe request ID, to distinguish repeated calls without logging additional prompt text.
