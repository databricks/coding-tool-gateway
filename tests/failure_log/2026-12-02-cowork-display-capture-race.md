- date: 2026-12-02
- test: `tests/test_macos_cowork_harness.py::test_routing_display_requires_a_card_for_each_child`
- kind: test bug
- PR: #1957

In CI run 46956892997, the native child completed the hidden-file read with the selected model, but the display assertion inspected snapshots captured before its card rendered. The immediately following final UI snapshot contained the correct card. The oracle now captures fresh native snapshots for up to 30 seconds. Per-child labels and same-snapshot card counts remain mandatory; delayed rendering and transient snapshot failures are covered alongside missing-card failures.
