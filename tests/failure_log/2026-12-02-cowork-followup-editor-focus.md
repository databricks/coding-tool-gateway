- date: 2026-12-02
- test: macOS Cowork Smart Routing restore-on follow-up, run 46893810112
- kind: test bug
- PR: #1998

The same-session disabled task and both native log views passed. The on command
also succeeded, but its subsequent Send action lost the Accessibility tree; final
capture showed the new-session page. The harness relied on an unchecked AXFocused
setter before keyboard input. Focus the actual composer with the existing native
pointer driver before typing or pasting, and capture each follow-up prompt before
sending. Keep the same-task, exact-output and native routing assertions unchanged;
this candidate still requires live verification.
