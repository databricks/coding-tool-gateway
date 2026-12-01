- date: 2026-11-25
- test: CUJ 4 Auto model chooser after Escape
- kind: pending investigation
- PR: #1830

Job 139326832616, artifact 15038768611: after selecting Opus, focusing another row and pressing Escape, the footer retained Opus. Reopening `/model auto` showed the Opus heading but no model rows in the screen or raw terminal stream; the wait for the focused row expired. The chooser implementation matches rebased main; the missing-render cause is unproven.
