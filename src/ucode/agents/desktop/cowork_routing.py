"""Native Cowork plugin agents and hooks for opt-in subagent routing."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import sys
import time
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from ucode import claude_answer_delivery, config_io, metrics
from ucode.agents.desktop import claude_config
from ucode.agents.desktop.claude import active_gateway_profile
from ucode.constants import (
    AGENT_CLAUDE,
    COWORK_HARNESS,
    ENABLE_SUBAGENT_ROUTING_ENV_VAR,
    MODEL_PROVIDER_SERVICE_HEADER,
    MODEL_SERVICE_PARENT_SCHEMA_HEADER,
)
from ucode.databricks import ensure_pat_bearer, get_databricks_token
from ucode.managed_config import load_managed_state
from ucode.os_compatibility import subprocess_cross_os
from ucode.smart_routing import (
    claude_routing,
    orchestrator,
    route_validation,
    routing,
    session_log,
)
from ucode.smart_routing.config import resolve_environment
from ucode.state_file import read_state_file
from ucode.workspace import state_workspace_key, workspace_id_args, workspace_key

ENABLED_STATE_KEY = "cowork_smart_routing_enabled"
ORCHESTRATOR_NOTE = (
    "In Claude Desktop, enabled Cowork Smart Routing is this session's orchestration opt-in "
    "(the CLI's ENABLE_SMART_ROUTER_ORCHESTRATOR=1), and its role agents are `ug:<role>`.\n"
)
CONFIG_FILENAME = "cowork-routing.json"
HOOK_COMMAND = "cowork-router-hook"
PLUGIN_NAME = "ug"
ROUTE_TIMEOUT_SECONDS = routing.REQUEST_TIMEOUT_S
HOOK_TIMEOUT_SECONDS = 60
MAX_VALIDATION_SESSIONS = 128
REQUESTED_ROUTING_KEY = "routing_requested"
INHERITED_ROUTING_KEY = "workspace_inherited"


def is_enabled(state: dict) -> bool:
    override = state.get(ENABLED_STATE_KEY)
    if isinstance(override, bool):
        return override
    managed = load_managed_state(state_workspace_key(state)) or {}
    agent = (managed.get("enabled_agents") or {}).get("claude") or {}
    return agent.get("smart_routing_enabled") is True


def configuration(state: dict, profile: dict | None) -> dict | None:
    if not is_enabled(state):
        return None
    if profile is None or state.get("custom_oauth"):
        raise RuntimeError("Configure a supported Unity Gateway Desktop profile before routing.")
    return {
        "version": 1,
        "workspace": state["workspace"],
        "workspace_id": state.get("workspace_id"),
        "profile": state["profile"],
        "use_pat": bool(state.get("use_pat")),
        **_profile_routing_fields(profile),
        "router_name": routing.configured_router_name(),
        # Cowork hooks run under Desktop, not a ug launch, so the policy layer is
        # captured here at configure time like router_name instead of read from
        # the live env. The raw env read would miss a SMART_ROUTER_CONFIG_VERSION
        # preset the configure flow never expanded, so resolve it here; a preset
        # change needs a reconfigure to reach Desktop, as with router_name.
        "policy_version": routing.configured_policy_version(
            resolve_environment(agent=AGENT_CLAUDE)
        ),
    }


def _profile_routing_fields(profile: dict, *, require_models: bool = True) -> dict:
    models = list(
        dict.fromkeys(
            model
            for entry in profile.get("inferenceModels", [])
            if isinstance(entry, dict) and isinstance(model := entry.get("name"), str) and model
        )
    )
    if require_models and not models:
        raise RuntimeError("Cowork routing needs at least one model in the Desktop profile.")
    models = routing.capped_route_models(models)
    headers = profile.get("inferenceCustomHeaders") or {}
    return {
        "models": models,
        "model_display_names": {
            entry["name"]: label
            for entry in profile.get("inferenceModels", [])
            if isinstance(entry, dict)
            and entry.get("name") in models
            and isinstance(label := entry.get("labelOverride"), str)
            and label.strip()
        },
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
    shutil.copytree(
        orchestrator.skill_directory() / "agents", plugin_root / "agents", dirs_exist_ok=True
    )
    skill = plugin_root / "skills/smart-router"
    skill.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("cowork_smart_router.md"), skill / "SKILL.md")
    (plugin_root / "hooks").mkdir(exist_ok=True)
    (plugin_root / "hooks/cowork-display.ts").write_text(
        Path(__file__).with_name("cowork_display.ts").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config_io.atomic_write_json(
        plugin_root / "hooks/cowork-display.json",
        {
            "routeCommand": hook_argv(config["workspace"]),
            "logsCommand": [
                sys.executable,
                "-m",
                "ucode.cli",
                "smart-router-logs",
                "--harness",
                COWORK_HARNESS,
            ],
        },
    )
    command = subprocess_cross_os.bash_command(hook_argv(config["workspace"]))
    command += f' --config "${{CLAUDE_PLUGIN_ROOT}}/{CONFIG_FILENAME}"'
    groups = (hooks or {}).setdefault("hooks", {})
    for event in ("SessionStart", "UserPromptSubmit"):
        group: dict[str, Any] = {
            "hooks": [{"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}]
        }
        groups.setdefault(event, []).append(group)
    config_io.atomic_write_json(
        plugin_root / "hooks" / "hooks.json", {"hooks": groups, "modules": ["./cowork-display.ts"]}
    )


def _controls_path(config: dict, payload: dict) -> Path | None:
    validation = _validation_path(config, payload)
    return validation.with_suffix(".cowork.json") if validation is not None else None


def _enabled(config: dict, payload: dict) -> bool:
    path = _controls_path(config, payload)
    if path is not None and path.exists():
        controls = config_io.read_json_safe(path)
        flag = controls.get(ENABLE_SUBAGENT_ROUTING_ENV_VAR)
        if flag not in ("0", "1"):
            return False
        if controls.get(INHERITED_ROUTING_KEY) is not True:
            return flag == "1" or controls.get(REQUESTED_ROUTING_KEY) is True
    full = read_state_file(config_io.APP_DIR / "state.json")
    key = workspace_key(config["workspace"], config.get("workspace_id"))
    saved = full.get("workspaces", {}).get(key, {})
    return is_enabled(
        {**saved, "workspace": config["workspace"], "workspace_id": config.get("workspace_id")}
    )


def _orchestrator_output(payload: dict, config: dict, controls_config: dict) -> dict:
    """Refresh changed candidates before enabling orchestration."""
    context = orchestrator.DISABLED_CONTEXT
    _refresh_profile_verdict(config, payload, controls_config)
    path = _validation_path(controls_config, payload)
    inputs = _validation_path(config, payload)
    verdict = config_io.read_json_safe(path) if path is not None else {}
    valid = (
        bool(config.get("models"))
        and inputs is not None
        and verdict.get("routing_inputs_key") == inputs.stem
        and verdict.get("routing_disabled") is False
    )
    if _publish_controls(controls_config, payload, valid):
        active = orchestrator.active_context(
            "claude", role_plugin=PLUGIN_NAME, note=ORCHESTRATOR_NOTE
        )
        if active is None:
            return {}
        context = f"{claude_answer_delivery.UNAVAILABLE_CONTEXT}\n\n{active}"
    return {
        "hookSpecificOutput": {
            "hookEventName": payload["hook_event_name"],
            "additionalContext": context,
        }
    }


def session_controls_lock() -> AbstractContextManager[None]:
    return claude_config.locked(config_io.APP_DIR / "cowork-routing-sessions.lock")


def _publish_controls(
    config: dict,
    payload: dict,
    available: bool,
    *,
    requested: bool | None = None,
    materialize: bool = False,
) -> bool:
    path = _controls_path(config, payload)
    if path is None:
        return False
    with session_controls_lock():
        saved = config_io.read_json_safe(path)
        inherited = requested is None and (
            not path.exists() or saved.get(INHERITED_ROUTING_KEY) is True
        )
        if requested is None:
            requested = _enabled(config, payload)
        enabled = requested and available
        if not path.exists() and not materialize and (enabled or not requested):
            return enabled
        controls: dict[str, Any] = {ENABLE_SUBAGENT_ROUTING_ENV_VAR: "1" if enabled else "0"}
        if requested and not available:
            controls[REQUESTED_ROUTING_KEY] = True
        if inherited:
            controls[INHERITED_ROUTING_KEY] = True
        if saved != controls:
            config_io.atomic_write_json(path, controls)
        return enabled


def _refresh_profile_verdict(config: dict, payload: dict, controls_config: dict) -> None:
    if not _enabled(controls_config, payload):
        return
    if not config.get("models"):
        _remember_unavailable_inputs(config, payload, controls_config)
        return
    path = _validation_path(controls_config, payload)
    inputs = _validation_path(config, payload)
    if path is None or inputs is None:
        return
    verdict = config_io.read_json_safe(path)
    if verdict and verdict.get("routing_inputs_key") != inputs.stem:
        _validated(config, payload, None, controls_config)


def _control_output(config: dict, payload: dict, controls_config: dict) -> dict:
    path = _controls_path(controls_config, payload)
    if path is None or payload.get("agent_id"):
        return {}
    action = payload.get("action", "status")
    if action not in {"on", "off", "status"}:
        return {}
    if action == "status":
        _refresh_profile_verdict(config, payload, controls_config)
    if action == "on":
        _publish_controls(controls_config, payload, False, requested=True)
    if action == "on" and config.get("models"):
        validation = _validation_path(controls_config, payload)
        if validation is not None:
            validation.unlink(missing_ok=True)
        token = _routing_token(config, payload, controls_config)
        if not _validated(config, payload, token, controls_config):
            return {
                "enabled": False,
                "controls_path": str(path),
                "router_name": config["router_name"],
                "text": "Smart Router could not validate this session's model list.",
            }
    verdict_path = _validation_path(controls_config, payload)
    verdict = config_io.read_json_safe(verdict_path) if verdict_path else {}
    available = bool(config.get("models")) and verdict.get("routing_disabled") is not True
    enabled = _publish_controls(
        controls_config,
        payload,
        available,
        requested=False if action == "off" else None,
        materialize=True,
    )
    return {
        "enabled": enabled,
        "controls_path": str(path),
        "router_name": config["router_name"],
        "text": f"Smart Router is {'on' if enabled else 'off'}",
    }


def _provider(config: dict) -> str | None:
    return next(
        (
            value
            for name, value in config["headers"].items()
            if name.casefold() == MODEL_PROVIDER_SERVICE_HEADER.casefold()
        ),
        None,
    )


def _validation_path(config: dict, payload: dict) -> Path | None:
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        return None
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    key = hashlib.sha256(f"{fingerprint}:{session}".encode()).hexdigest()
    directory = _cache_directory(config["workspace"], config.get("workspace_id"))
    return directory / f"{key}.json"


def _remember_unavailable_inputs(config: dict, payload: dict, controls_config: dict) -> None:
    path = _validation_path(controls_config, payload)
    inputs = _validation_path(config, payload)
    if path is None or inputs is None:
        return
    verdict = {
        "routing_disabled": True,
        "validation_unavailable": True,
        "routing_inputs_key": inputs.stem,
    }
    if config_io.read_json_safe(path) != verdict:
        config_io.atomic_write_json(path, verdict)
        _prune_cache(path.parent)


def _routing_token(config: dict, payload: dict, controls_config: dict) -> str | None:
    """Cached rejections must survive temporary authentication failures."""
    path = _validation_path(controls_config, payload)
    inputs = _validation_path(config, payload)
    verdict = config_io.read_json_safe(path) if path is not None else {}
    cached_rejection = (
        inputs is not None
        and verdict.get("routing_inputs_key") == inputs.stem
        and verdict.get("routing_disabled") is True
        and verdict.get("validation_unavailable") is not True
    )
    if cached_rejection:
        return None
    try:
        if config["use_pat"]:
            ensure_pat_bearer(config["profile"])
        return get_databricks_token(config["workspace"], config["profile"])
    except Exception:
        _remember_unavailable_inputs(config, payload, controls_config)
        raise


def _validated(config: dict, payload: dict, token: str | None, controls_config: dict) -> bool:
    path = _validation_path(controls_config, payload)
    inputs = _validation_path(config, payload)
    if path is None or inputs is None:
        return False
    verdict = config_io.read_json_safe(path)
    if verdict.get("routing_inputs_key") != inputs.stem or (
        verdict.get("validation_unavailable") is True and token is not None
    ):
        try:
            if token is None:
                if config["use_pat"]:
                    ensure_pat_bearer(config["profile"])
                token = get_databricks_token(config["workspace"], config["profile"])
            verdict = route_validation.validate(
                config["workspace"],
                token,
                routing.route_options_for(config["models"], "claude"),
                router_name=config["router_name"],
                provider=_provider(config),
            )
        except Exception as exc:  # noqa: BLE001 -- A changed profile can retry when its inputs change again.
            logging.getLogger(__name__).warning(
                "Cowork validation unavailable (%s).", type(exc).__name__
            )
            verdict = {
                "routing_disabled": True,
                "validation_unavailable": True,
                "reason": "Cowork profile validation unavailable",
            }
        verdict = {**verdict, "routing_inputs_key": inputs.stem}
        config_io.atomic_write_json(path, verdict)
        _prune_cache(path.parent)
        if verdict.get("routing_disabled"):
            session_log.append_route_validation(COWORK_HARNESS, payload["session_id"], verdict)
    valid = verdict.get("routing_disabled") is False
    _publish_controls(controls_config, payload, valid)
    return valid


def _cache_directory(workspace: str, workspace_id: str | None) -> Path:
    key = hashlib.sha256(workspace_key(workspace, workspace_id).encode()).hexdigest()
    return config_io.APP_DIR / "cowork-routing-sessions" / key


def _prune_cache(directory: Path) -> None:
    files = []
    for path in directory.glob("*.json"):
        if path.name.endswith(".cowork.json"):
            continue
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


def hook_output(payload: object, config: dict, controls_config: dict | None = None) -> dict:
    if not isinstance(payload, dict):
        return {}
    controls_config = controls_config if controls_config is not None else config
    event = payload.get("hook_event_name")
    if event == "NativeControl":
        return _control_output(config, payload, controls_config)
    compacted = event == "SessionStart" and payload.get("source") == "compact"
    # Before the routing check, so a session whose routing was turned off is told to stop.
    if not payload.get("agent_id") and (event == "UserPromptSubmit" or compacted):
        return _orchestrator_output(payload, config, controls_config)
    if not _enabled(controls_config, payload):
        return {}
    if event == "NativeDisplay":
        session_log.append_cowork_display(payload)
        return {}
    if event not in {"SessionStart", "NativeRoute"}:
        return {}
    if event != "SessionStart" and not _eligible_spawn(payload):
        return {}
    if not config.get("models"):
        return {}
    token = _routing_token(config, payload, controls_config)
    if token is None or not _validated(config, payload, token, controls_config):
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
        policy_version = config.get("policy_version")
        decision, selection_error = routing.select_route(
            config["workspace"],
            token,
            task,
            routing.route_options_for(config["models"], "claude"),
            router_name=config["router_name"],
            provider=_provider(config),
            timeout=ROUTE_TIMEOUT_SECONDS,
            attribution_headers=attribution,
            # Cowork hook payloads carry the same session transcript_path as Claude Code.
            policy_version=policy_version,
            latest_user_instruction=(
                claude_routing.latest_user_instruction(payload) if policy_version else None
            ),
        )
        return decision, selection_error

    route = routing.resolve_spawn_route(
        payload,
        is_spawn_agent=claude_routing.is_spawn_agent_tool,
        decision_fn=select_child_route,
        model_id_mapper=lambda model: model,
    )
    if not _enabled(controls_config, payload):
        return {}
    if route is None:
        return _selection_failure(selection_error)
    display_model = (config.get("model_display_names") or {}).get(route.routed_model)
    display_model = display_model or routing.unwrap_anthropic_gateway_model(route.routed_model)
    session_log.append_decision(
        COWORK_HARNESS,
        payload,
        route.task,
        route.decision,
        route.routed_model,
        routing_ms=round((time.monotonic() - started) * 1000),
        display_model=display_model,
        candidate_display_names=config.get("model_display_names"),
    )
    session_log.append_cowork_display(payload)
    return {
        "model": route.routed_model,
        "display_model": display_model,
        "rationale": route.decision.rationale,
    }


def _eligible_spawn(payload: dict) -> bool:
    tool_input = payload.get("tool_input")
    if not claude_routing.is_spawn_agent_tool(payload.get("tool_name")) or not isinstance(
        tool_input, dict
    ):
        return False
    if tool_input.get("resume") or routing.spawn_assignment(tool_input) is None:
        return False
    allowed = {
        "general-purpose",
        *(f"{PLUGIN_NAME}:{role}" for role in orchestrator.role_names()),
    }
    agent_type = tool_input.get("subagent_type", "general-purpose")
    return isinstance(agent_type, str) and agent_type in allowed


def run_hook(payload: object, path: Path, workspace: str) -> dict:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if config.get("version") != 1 or config.get("workspace") != workspace:
            return {}
        profile = active_gateway_profile(workspace, config.get("workspace_id"))
        if profile is None:
            return {}
        if (
            isinstance(payload, dict)
            and payload.get("hook_event_name") == "NativeControl"
            and payload.get("action") == "off"
        ):
            return hook_output(payload, config)
        # Session controls retain the generated identity; validation follows current candidates.
        current = {**config, **_profile_routing_fields(profile, require_models=False)}
        return hook_output(payload, current, controls_config=config)
    except Exception as exc:  # noqa: BLE001 -- Routing hooks preserve normal delegation on failure.
        logging.getLogger(__name__).warning(
            "Cowork Smart Routing hook failed (%s). Continuing with normal delegation.",
            type(exc).__name__,
        )
        metrics.failure(metrics.COMMAND_OPERATION, exc, continued_with_fallback=True)
        return {}
