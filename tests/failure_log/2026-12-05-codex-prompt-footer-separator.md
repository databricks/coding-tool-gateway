- date: 2026-12-05
- test: `tests/e2e_cuj/test_cuj4_smart_routing.py` Codex startup and shared journey fixture
- kind: test bug
- PR: #2115

Latest-agent CUJs on main (run 47435204301, job 145398585867) and related PR #2115
(run 47450358836, job 145450350822) both reported seven failures and eight setup
errors with Codex 0.174.0: the ready screen inserts a horizontal separator between
the prompt and model/directory footer, which the shared terminal driver rejected.
Accept one line containing only light horizontal rules and optional whitespace;
keep the directory/footer checks and reject intervening text or other rule shapes.
Captured-screen regressions cover the new layout alongside the existing 0.156
layout. A fresh live latest-agent run remains required after this fix.
