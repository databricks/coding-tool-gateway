"""Claude Code hook configuration for smart subagent routing.

Written into ``~/.claude/ucode-settings.json`` under Claude Code's hook events.
The native Claude mod routes subagent calls. ``SessionStart`` and
``SubagentStart`` hooks drive the canary/audit trail.
"""

from __future__ import annotations

import shlex

from ucode.databricks import build_auth_token_argv
from ucode.smart_routing import hooks
from ucode.workspace import workspace_id_args

ROUTING_HOOK_COMMAND_MARKER = "claude-router-hook"
ROUTE_FIRST_PROMPT_EVENT = "route-first-prompt"
ROUTE_SUBAGENT_MOD_EVENT = "route-subagent-mod"
ROUTE_VALIDATION_MOD_EVENT = "route-validation-mod"
AUTO_MODEL_SWITCH_EVENT = "auto-model-switch"
AUTO_VALIDATION_MOD_EVENT = "auto-validation-mod"
MOD_EVENTS = frozenset(
    {ROUTE_SUBAGENT_MOD_EVENT, ROUTE_VALIDATION_MOD_EVENT, AUTO_VALIDATION_MOD_EVENT}
)
FIRST_PROMPT_HOOK_MARKER = f"{ROUTING_HOOK_COMMAND_MARKER} {ROUTE_FIRST_PROMPT_EVENT}"
FIRST_PROMPT_SOCKET_ENV = "UCODE_CLAUDE_V2_SOCKET"


def auto_model_switch_output(payload: dict, models: list[str], controls: str | None) -> dict | None:
    from pathlib import Path

    from ucode.smart_routing.session_env import read_validation_result

    selected = payload.get("requested_model", payload.get("to_model"))
    if (
        not controls
        or not isinstance(selected, str)
        or selected.removesuffix("[1m]") not in {model.removesuffix("[1m]") for model in models}
    ):
        return None
    result = read_validation_result(Path(controls))
    if not result or result.get("routing_disabled") is not True or result.get("validation_failed"):
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreModelSwitch",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Smart routing unsupported for this session's model list.",
        }
    }


def sync_smart_routing_hooks(doc: dict, state: dict, *, enabled: bool) -> None:
    """Synchronize ucode-managed lifecycle hooks, removing legacy routing hooks."""
    groups = _routing_hook_groups(state) if enabled else {}
    hooks.sync_managed_hooks(doc, ROUTING_HOOK_COMMAND_MARKER, groups)


def remove_smart_routing_hooks(doc: dict) -> bool:
    """Remove only ucode-managed smart-routing hooks."""
    return hooks.remove_managed_hooks(doc, ROUTING_HOOK_COMMAND_MARKER)


def sync_first_prompt_hook(doc: dict, executable: str) -> None:
    """Add the first-prompt hook to a per-launch settings document."""
    groups = {
        "UserPromptSubmit": [
            {
                "hooks": [
                    _routing_command_hook(
                        [executable, ROUTING_HOOK_COMMAND_MARKER, ROUTE_FIRST_PROMPT_EVENT],
                        status="Selecting a model with Smart Routing",
                    )
                ]
            }
        ]
    }
    hooks.sync_managed_hooks(doc, FIRST_PROMPT_HOOK_MARKER, groups)


def _routing_hook_groups(state: dict) -> dict[str, list[dict]]:
    session_argv = routing_hook_argv(state, "session-start")
    subagent_argv = routing_hook_argv(state, "record-subagent")
    return {
        "SessionStart": [
            {
                "matcher": "startup|resume|clear",
                "hooks": [_routing_command_hook(session_argv)],
            }
        ],
        "SubagentStart": [
            {
                "hooks": [_routing_command_hook(subagent_argv)],
            }
        ],
    }


def routing_hook_argv(state: dict, event: str) -> list[str]:
    """Build the shared CLI command for a lifecycle hook or native mod request."""
    workspace = str(state.get("workspace") or "")
    argv = [
        build_auth_token_argv(workspace, state.get("profile"), use_pat=bool(state.get("use_pat")))[
            0
        ],
        ROUTING_HOOK_COMMAND_MARKER,
        event,
    ]
    if event not in MOD_EVENTS:
        return argv
    argv += ["--host", workspace, *workspace_id_args(workspace)]
    profile = state.get("profile")
    if isinstance(profile, str) and profile:
        argv += ["--profile", profile]
    if state.get("use_pat"):
        argv.append("--use-pat")
    provider = state.get("_claude_launch_provider")
    if isinstance(provider, str) and provider:
        argv += ["--provider", provider]
    # The route-subagent hook resolves the router's chosen arm back to a routable
    # workspace id, so it needs the discovered claude model ids.
    claude_models = state.get("claude_models")
    if isinstance(claude_models, dict):
        for model in claude_models.values():
            if isinstance(model, str) and model:
                argv += ["--model", model]
    return argv


def _routing_command_hook(argv: list[str], *, status: str | None = None) -> dict:
    hook = {
        "type": "command",
        "command": shlex.join(argv),
        "timeout": 35,
    }
    if status:
        hook["statusMessage"] = status
    return hook
