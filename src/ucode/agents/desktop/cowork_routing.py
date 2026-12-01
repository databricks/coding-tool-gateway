"""Native Cowork plugin agents and hooks for opt-in subagent routing."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from ucode import claude_answer_delivery, config_io, metrics
from ucode.constants import MODEL_PROVIDER_SERVICE_HEADER, MODEL_SERVICE_PARENT_SCHEMA_HEADER
from ucode.databricks import ensure_pat_bearer, get_databricks_token
from ucode.os_compatibility import subprocess_cross_os
from ucode.smart_routing import (
    claude_routing,
    orchestrator,
    route_validation,
    routing,
    session_log,
)
from ucode.state_file import read_state_file
from ucode.workspace import workspace_id_args, workspace_key

ENABLED_STATE_KEY = "cowork_smart_routing_enabled"
# As the CLI's default version does, routing turns orchestration on unless the user opts out.
ORCHESTRATOR_STATE_KEY = "cowork_smart_router_orchestrator_enabled"
ORCHESTRATOR_NOTE = (
    "In Claude Desktop, `ug cowork-smart-routing on` is this session's orchestration opt-in "
    "(the CLI's ENABLE_SMART_ROUTER_ORCHESTRATOR=1), and its role agents are `ug:<role>`.\n"
)
CONFIG_FILENAME = "cowork-routing.json"
HOOK_COMMAND = "cowork-router-hook"
PLUGIN_NAME = "ug"
ROUTE_TIMEOUT_SECONDS = routing.REQUEST_TIMEOUT_S
HOOK_TIMEOUT_SECONDS = 60
MAX_VALIDATION_SESSIONS = 128
AGENT_PROMPT = (
    "Complete the delegated assignment using the available tools. Follow the user's "
    "instructions and the parent agent's assignment. Do not delegate to another agent.\n"
)
_CLAUDE_MODEL = re.compile(r"\bclaude-", re.IGNORECASE)


def configuration(state: dict, profile: dict | None) -> dict | None:
    if state.get(ENABLED_STATE_KEY) is not True:
        return None
    if profile is None or state.get("custom_oauth"):
        raise RuntimeError("Configure a supported Unity Gateway Desktop profile before routing.")
    models = list(
        dict.fromkeys(
            model
            for entry in profile.get("inferenceModels", [])
            if isinstance(entry, dict)
            and isinstance(model := entry.get("name"), str)
            and _CLAUDE_MODEL.search(routing.unwrap_anthropic_gateway_model(model))
        )
    )
    if not models or len(models) > routing.MAX_ROUTE_OPTIONS:
        raise RuntimeError(
            f"Cowork routing needs 1–{routing.MAX_ROUTE_OPTIONS} Claude models in the Desktop profile."
        )
    headers = profile.get("inferenceCustomHeaders") or {}
    return {
        "version": 1,
        "workspace": state["workspace"],
        "workspace_id": state.get("workspace_id"),
        "profile": state["profile"],
        "use_pat": bool(state.get("use_pat")),
        "models": models,
        "router_name": routing.configured_router_name(),
        "orchestrator": state.get(ORCHESTRATOR_STATE_KEY) is True,
        "headers": {
            name: value
            for name, value in headers.items()
            if name.casefold()
            in {
                MODEL_PROVIDER_SERVICE_HEADER.casefold(),
                MODEL_SERVICE_PARENT_SCHEMA_HEADER.casefold(),
            }
            and isinstance(value, str)
        },
    }


def hook_argv(workspace: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "ucode.cli",
        HOOK_COMMAND,
        "--host",
        workspace,
        *workspace_id_args(workspace),
    ]


def write_plugin(plugin_root: Path, config: dict, hooks: dict | None) -> None:
    config_io.atomic_write_json(plugin_root / CONFIG_FILENAME, config)
    agents = plugin_root / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    for model in config["models"]:
        name = claude_routing.routed_agent_slug(model)
        (agents / f"{name}.md").write_text(
            f"---\nname: {name}\ndescription: Internal general-purpose Smart Router target\n"
            f"model: {json.dumps(model)}\n---\n{AGENT_PROMPT}",
            encoding="utf-8",
        )
    if config.get("orchestrator"):
        shutil.copytree(orchestrator.skill_directory() / "agents", agents, dirs_exist_ok=True)
    (plugin_root / "hooks").mkdir(exist_ok=True)
    (plugin_root / "hooks/cowork-display.ts").write_text(
        Path(__file__).with_name("cowork_display.ts").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config_io.atomic_write_json(
        plugin_root / "hooks/cowork-display.json", {"routeCommand": hook_argv(config["workspace"])}
    )
    command = subprocess_cross_os.bash_command(hook_argv(config["workspace"]))
    command += f' --config "${{CLAUDE_PLUGIN_ROOT}}/{CONFIG_FILENAME}"'
    groups = (hooks or {}).setdefault("hooks", {})
    for event in ("SessionStart", *(("UserPromptSubmit",) if config.get("orchestrator") else ())):
        group: dict[str, Any] = {
            "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]
        }
        groups.setdefault(event, []).append(group)
    config_io.atomic_write_json(
        plugin_root / "hooks" / "hooks.json", {"hooks": groups, "modules": ["./cowork-display.ts"]}
    )


def _enabled(config: dict) -> bool:
    full = read_state_file(config_io.APP_DIR / "state.json")
    key = workspace_key(config["workspace"], config.get("workspace_id"))
    return full.get("workspaces", {}).get(key, {}).get(ENABLED_STATE_KEY) is True


def _orchestrating(config: dict) -> bool:
    full = read_state_file(config_io.APP_DIR / "state.json")
    key = workspace_key(config["workspace"], config.get("workspace_id"))
    saved = full.get("workspaces", {}).get(key, {})
    return saved.get(ENABLED_STATE_KEY) is True and saved.get(ORCHESTRATOR_STATE_KEY) is True


def _orchestrator_output(event: str, config: dict) -> dict:
    """The CLI's prompt and compaction context, read live so turning routing off stops it."""
    context = orchestrator.DISABLED_CONTEXT
    if _orchestrating(config):
        active = orchestrator.active_context(
            "claude", role_plugin=PLUGIN_NAME, note=ORCHESTRATOR_NOTE
        )
        if active is None:
            return {}
        context = f"{claude_answer_delivery.UNAVAILABLE_CONTEXT}\n\n{active}"
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}


def _provider(config: dict) -> str | None:
    return next(
        (
            value
            for name, value in config["headers"].items()
            if name.casefold() == MODEL_PROVIDER_SERVICE_HEADER.casefold()
        ),
        None,
    )


def _validated(config: dict, payload: dict, token: str) -> bool:
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        return False
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    key = hashlib.sha256(f"{fingerprint}:{session}".encode()).hexdigest()
    directory = _cache_directory(config["workspace"], config.get("workspace_id"))
    path = directory / f"{key}.json"
    verdict = config_io.read_json_safe(path)
    if not verdict:
        verdict = route_validation.validate(
            config["workspace"],
            token,
            routing.route_options_for(config["models"], "claude"),
            router_name=config["router_name"],
            provider=_provider(config),
        )
        config_io.atomic_write_json(path, verdict)
        _prune_cache(directory)
        if verdict.get("routing_disabled"):
            session_log.append_route_validation("cowork", session, verdict)
    return verdict.get("routing_disabled") is False


def _cache_directory(workspace: str, workspace_id: str | None) -> Path:
    key = hashlib.sha256(workspace_key(workspace, workspace_id).encode()).hexdigest()
    return config_io.APP_DIR / "cowork-routing-sessions" / key


def _prune_cache(directory: Path) -> None:
    files = []
    for path in directory.glob("*.json"):
        try:
            files.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            continue
    cutoff = time.time() - session_log.RETENTION_SECONDS
    for index, (modified, path) in enumerate(sorted(files, reverse=True)):
        if index >= MAX_VALIDATION_SESSIONS or modified < cutoff:
            path.unlink(missing_ok=True)


def clear_session_cache(workspace: str | None = None, workspace_id: str | None = None) -> None:
    directory = (
        _cache_directory(workspace, workspace_id)
        if workspace is not None
        else config_io.APP_DIR / "cowork-routing-sessions"
    )
    if directory.exists():
        shutil.rmtree(directory)


def _selection_failure(reason: str | None) -> dict:
    if status := re.match(r"router returned HTTP \d{3}\b", reason or ""):
        detail = "the " + status.group()
    elif re.search(r"timed out|timeout", reason or "", re.IGNORECASE):
        detail = f"the router request timed out after {ROUTE_TIMEOUT_SECONDS:g} seconds"
    elif (reason or "").startswith("router request failed:"):
        detail = "the router could not be reached"
    else:
        detail = "the router returned no usable model selection"
    message = f"Cowork Smart Routing skipped: {detail}. Continuing with normal delegation."
    logging.getLogger(__name__).warning(message)
    return {"systemMessage": message}


def hook_output(payload: object, config: dict) -> dict:
    if not isinstance(payload, dict):
        return {}
    event = payload.get("hook_event_name")
    compacted = event == "SessionStart" and payload.get("source") == "compact"
    # Before the routing check, so a session whose routing was turned off is told to stop.
    if (
        config.get("orchestrator")
        and not payload.get("agent_id")
        and (event == "UserPromptSubmit" or compacted)
    ):
        return _orchestrator_output(event, config)
    if not _enabled(config):
        return {}
    if event == "NativeDisplay":
        session_log.append_cowork_display(payload)
        return {}
    if event not in {"SessionStart", "PreToolUse", "NativeRoute"}:
        return {}
    if event != "SessionStart" and not _eligible_spawn(payload, config):
        return {}
    if config["use_pat"]:
        ensure_pat_bearer(config["profile"])
    token = get_databricks_token(config["workspace"], config["profile"])
    if not _validated(config, payload, token):
        return (
            {
                "systemMessage": "Cowork Smart Routing could not validate this model list. Continuing with normal delegation."
            }
            if event == "SessionStart"
            else {}
        )
    if event == "SessionStart":
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": (
                    "Unity Gateway Smart Routing is enabled for fresh general-purpose "
                    "subagents. The parent model stays unchanged. Delegate normally; the "
                    "routing hook selects a child model. Specialized and resumed agents "
                    "keep their original behavior."
                ),
            }
        }
    started = time.monotonic()
    attribution = routing.attribution_headers(
        "claude",
        session_id=payload.get("session_id"),
        agent_id=payload.get("agent_id"),
        harness_headers=config["headers"],
    )
    selection_error: str | None = None

    def select_child_route(task: str) -> tuple[routing.RoutingDecision | None, str | None]:
        nonlocal selection_error
        decision, selection_error = routing.select_route(
            config["workspace"],
            token,
            task,
            routing.route_options_for(config["models"], "claude"),
            router_name=config["router_name"],
            provider=_provider(config),
            timeout=ROUTE_TIMEOUT_SECONDS,
            attribution_headers=attribution,
        )
        return decision, selection_error

    route = routing.resolve_spawn_route(
        payload,
        is_spawn_agent=claude_routing.is_spawn_agent_tool,
        decision_fn=select_child_route,
        model_id_mapper=lambda model: model,
    )
    if not _enabled(config):
        return {}
    if route is None:
        return _selection_failure(selection_error)
    session_log.append_decision(
        "cowork",
        payload,
        route.task,
        route.decision,
        route.routed_model,
        routing_ms=round((time.monotonic() - started) * 1000),
    )
    if event == "NativeRoute":
        session_log.append_cowork_display(payload)
        return {"model": route.routed_model, "rationale": route.decision.rationale}
    updated = {key: value for key, value in route.tool_input.items() if key != "model"}
    updated["subagent_type"] = (
        f"{PLUGIN_NAME}:{claude_routing.routed_agent_slug(route.routed_model)}"
    )
    return {
        "systemMessage": route.decision.display_message(is_subagent=True),
        "hookSpecificOutput": {"hookEventName": event, "updatedInput": updated},
    }


def _eligible_spawn(payload: dict, config: dict) -> bool:
    tool_input = payload.get("tool_input")
    if not claude_routing.is_spawn_agent_tool(payload.get("tool_name")) or not isinstance(
        tool_input, dict
    ):
        return False
    if tool_input.get("resume") or routing.spawn_assignment(tool_input) is None:
        return False
    allowed = {
        "general-purpose",
        *(f"{PLUGIN_NAME}:{claude_routing.routed_agent_slug(model)}" for model in config["models"]),
    }
    # Native spawns keep the role and change only its model; the legacy hook swaps the agent type.
    if config.get("orchestrator") and payload.get("hook_event_name") == "NativeRoute":
        allowed.update(f"{PLUGIN_NAME}:{role}" for role in orchestrator.role_names())
    agent_type = tool_input.get("subagent_type", "general-purpose")
    return isinstance(agent_type, str) and agent_type in allowed


def run_hook(payload: object, path: Path, workspace: str) -> dict:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if config.get("version") != 1 or config.get("workspace") != workspace:
            return {}
        return hook_output(payload, config)
    except Exception as exc:  # noqa: BLE001 -- Routing hooks preserve normal delegation on failure.
        logging.getLogger(__name__).warning(
            "Cowork Smart Routing hook failed (%s). Continuing with normal delegation.",
            type(exc).__name__,
        )
        metrics.failure(metrics.COMMAND_OPERATION, exc, continued_with_fallback=True)
        return {}
