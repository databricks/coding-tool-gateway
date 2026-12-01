- date: 2026-11-30
- test: Native savings launch rate-refresh cases
- kind: test bug
- PR: #850

Current main validates the route list on startup. The TLS fixture treated that POST connection as the rate response finishing. Serve and assert the validation request separately, and signal completion only for the rates GET.
