---
name: smart-router
description: Turn Smart Router and automatic orchestration on or off for this Cowork task.
disable-model-invocation: true
---

Use `/smart-router on` or `/smart-router off` in a Cowork task configured with Unity Gateway Smart Routing.
The native command changes this task only. The parent model and other tasks keep their settings.
No feedback is required. Existing children can finish. Off supersedes earlier Smart Router
Orchestrator instructions: stop automatic delegation and continue in the parent unless the user
explicitly requests a child. On restores routing and orchestration for subsequent work.

If the native command is unavailable, explain that the plugin must be refreshed with
`ug cowork-smart-routing on` and Claude Desktop restarted. Do not substitute Claude Code
CLI controls or change workspace settings from this skill.
