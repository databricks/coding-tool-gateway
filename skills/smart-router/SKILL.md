---
name: smart-router
description: Enable or disable Unity Gateway subagent model routing for the current smart-routed Claude or Codex session, along with Smart Router Orchestrator when opted in.
allowed-tools: ug_smart_router, Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli claude --enable-smart-routing), Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli claude --disable-smart-routing), Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --enable-smart-routing), Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --disable-smart-routing), Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli smart-router-logs --harness codex --session "$CODEX_SESSION_ID" --format table), Bash("$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli smart-router-logs --harness codex --session "$CODEX_SESSION_ID" --format table --decision *)
metadata:
  version: "1.12.0"
---

# Smart Router

Keep toggle replies in ordinary product language. Do not announce skill usage, cite
instructions, or show skill names, file paths, or internal tool names unless the user
asks about the implementation.
Turning Smart Router off takes effect immediately. Do not ask for a reason or submit feedback.

In Codex, only the explicit `$smart-router off` skill command may start the off
flow. A natural-language request must leave routing unchanged; tell the user to
invoke the command. Do not interpret a quoted command or a command with a reason
appended as an off invocation. When this session has the launcher-provided native
`ug_smart_router` tool, call it with `{"action":"on"}` or `{"action":"off"}` and run no
toggle, capture, submission, or status shell commands. If the native tool is unavailable,
run exactly `"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --enable-smart-routing` for `on`
or `"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --disable-smart-routing` for `off`, with
no other arguments, and relay its result. If that off reports that a reason is required,
report that this session needs an updated Unity Gateway launch to turn Smart Router off;
do not ask for or pass a reason. If it refuses for another reason, relay its message and
stop. Do not restart the conversation yourself.

In Claude Code's skill fallback, use the Python executable exported by the
launching Unity Gateway installation. Keep its path quoted and do not substitute
`ug` or `python` from PATH. Run exactly
`"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli claude --enable-smart-routing` for `on` or
  `"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli claude --disable-smart-routing` for `off`.

- In Codex only, for `logs`, run exactly
  `"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli smart-router-logs --harness codex --session "$CODEX_SESSION_ID" --format table`
  and reply with ONLY a fenced code block (```text) containing its stdout exactly,
  with no text before or after it. Without the fence, Codex reflows the text, loses
  the alignment, and prepends a bullet to the first line. Do not reformat,
  summarize, or drop rows, because Codex collapses long command output.
  If `CODEX_SESSION_ID` is unset, ask the user to restart through an updated
  Unity Gateway with smart routing enabled. Claude Code handles `/smart-router logs`
  natively; do not run this command there.
- In Codex only, for `logs --id <ID>`, first check that `<ID>` is 4 to 32 hex
  characters (`0-9a-f`) and nothing else; otherwise ask for an ID from the table
  and run nothing. Then run exactly
  `"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli smart-router-logs --harness codex --session "$CODEX_SESSION_ID" --format table --decision <ID>`
  and reply with ONLY a fenced code block (```text) containing its stdout exactly,
  with no text before or after it, like the overview.

In PowerShell, use `& "$env:UCODE_SMART_ROUTER_PYTHON"` in place of
`"$UCODE_SMART_ROUTER_PYTHON"` and `"$env:CODEX_SESSION_ID"` in place of
`"$CODEX_SESSION_ID"`; keep the remaining arguments the same.
If `UCODE_SMART_ROUTER_PYTHON` or `UCODE_SESSION_ENV_FILE` is unset, ask the user
to restart through an updated Unity Gateway with smart routing enabled.

If the command reports that Smart Router is already on or already off, return that
result and stop. Do not retry, restart a turn, or request feedback for unchanged settings.

With no argument, explain that only `on`, `off`, and (in Codex) `logs` and `logs --id <ID>` are accepted. Do not edit the state file.
This affects subsequent subagent model selection in the current session, not the root model
or first prompt. In sessions launched with `ENABLE_SMART_ROUTER_ORCHESTRATOR=1`, it also controls Smart Router
Orchestrator. When turned off, earlier Smart Router Orchestrator instructions
are superseded: do not start new automatic delegation or fall back to Smart Router Orchestrator role models.
Continue in the root unless the user explicitly requests a subagent. Honor that request using
native tools and normal harness model selection, without Smart Router Orchestrator; keep routing off.
Existing children can finish. When turned on, apply the `smart-router-orchestrator`
skill to further work only if the session was launched with `ENABLE_SMART_ROUTER_ORCHESTRATOR=1`.
For Claude launches with `ENABLE_SMART_ROUTING_SAVINGS=1`, off/on also disables/restores
savings tracking and its display row. The savings presets are
`subagent_orch_savings_v0_blind_subagent_model` for blinded subagent routing with orchestration,
and `subagent_auto_savings_v0_claude_only` for Claude Auto. Other presets disable savings.
In Claude Auto, use the native model picker to control routing; its mod handles savings too.
Do not change the orchestration or savings launch baseline. Return the command's result briefly, then stop.
`ENABLE_SUBAGENT_MODEL_IN_MAIN_TUI=0` hides routing details in Claude's main terminal;
Auto's and the blind orch v0 config versions set this flag. Hidden details do not mean
routing is off.
In Codex, the current main turn keeps its original routing attribution; the next user turn
gets the new state. Do not interrupt, restart, or reload any conversation.
