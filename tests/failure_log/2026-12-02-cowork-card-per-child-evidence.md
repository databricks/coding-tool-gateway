- date: 2026-12-02
- test: `tests/test_macos_cowork_harness.py::test_routing_display_requires_a_card_for_each_child`
- kind: caught regression
- PR: #1957

Pooled model text could let a single activity card satisfy two routed children. The oracle now joins each tool ID to its native description and counts matching button rows within each snapshot, rather than adding repeated snapshots. Zero or one card for two children fails; two matching cards pass, including a readable profile label.
