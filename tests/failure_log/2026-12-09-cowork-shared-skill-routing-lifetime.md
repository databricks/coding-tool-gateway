- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_skill_and_routing_share_one_owned_launch_without_replaying_tasks`
- kind: test bug
- PR: #2249

A dedicated skill launch introduced an additional native VM boot before the routing-on
launch. Controlled Desktop 4 and 7 attempts reproduced the vendor's 60-second guest
handshake failure even after clean shutdown; increasing parent termination time did not
fix it. Install the skill plugin and configure global routing before one fresh launch shared
by both tasks. Require actual skill success and full startup before routing, then preserve
model display, session controls and shutdown checks. Global routing-off retains its own
fresh launch. The cold journey gates after its existing arithmetic task and before file/tool
work, so guest preparation no longer overlaps that file task. Separate capability assertions keep their quarantine flags and missing results
fail. This reduces redundant boots; native validation must still establish reliability.
