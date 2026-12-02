- date: 2026-12-02
- test: `tests/integration/utils/traffic_ledger.py` smart-lane post-test check
- kind: test bug
- PR: pending

Codex reports `gpt-6.1-sol` in native session records, while the managed fixture
names the same UC model `system.ai.gpt-6-1-sol`. The ledger marked otherwise
passing smart-routing cases unmapped and failed the integration job. The mapping
now recognizes the dotted minor-version spelling only when that exact UC model
is in the fixture set, preserving the lane-separation guard.
