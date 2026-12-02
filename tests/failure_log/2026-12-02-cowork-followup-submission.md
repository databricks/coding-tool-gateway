- date: 2026-12-02
- test: macOS Cowork Smart Routing session controls, run 46880615090
- kind: test bug
- PR: #1998

The first native routing task completed, but the follow-up slash command remained
in the composer after AXPress reported success. Follow-up sends now use the same
native pointer driver already used by the folder menu. Both command receipts and
completed child inference are still required; a successful click is not a pass.
The folder error-path test checks failure semantics without pinning its old wording.
Live verification of this candidate is still pending.

Run 46883705611 reproduced the same composer state with real mouse input, so
AXPress alone was not the cause. Follow-up typing now also uses real keystrokes
rather than only setting the Accessibility value, preserving the strict command
and inference assertions. Live verification of this input candidate is pending.
