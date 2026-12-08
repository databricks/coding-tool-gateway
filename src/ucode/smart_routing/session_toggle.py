"""In-session Smart Router toggle run by the Claude mod and the smart-router skill.

``python -m ucode.smart_routing.session_toggle <claude|codex> <on|off>`` flips the
current session's routing through its controls file. It is not a ug CLI command:
outside an agent session it only reports that no controls exist.
"""

from __future__ import annotations

import os
import sys

from ucode import metrics
from ucode.constants import (
    AGENT_CLAUDE,
    AGENT_CODEX,
    ISAAC_LAUNCH_MODE_ENV_VAR,
    ISAAC_OMNI_LAUNCH_MODE,
)
from ucode.smart_routing.config import routing_toggle_values
from ucode.smart_routing.session_env import (
    CODEX_RELAY_ENV_VAR,
    CODEX_RELAY_ROUTING_ERROR,
    session_env_path,
    session_routing_enabled,
    set_session_environment,
)
from ucode.ui import print_err, print_success

# Omnigent matches these replies exactly; update Omnigent if either changes.
_STATE_REPLY = "Smart Router is {state} for this session"
_UNCHANGED_REPLY = "Smart Router is already {state} for this session"


def toggle_session_routing(
    enabled: bool | None,
    reason: str | None = None,
    *,
    agent: str,
    feedback_collected: bool = False,
) -> int | None:
    """Toggle this session's routing; ``None`` without session controls, else an exit code."""
    if enabled is None:
        return None
    from ucode.smart_routing.feedback import smart_router_feedback_required

    try:
        controls = session_env_path()
    except RuntimeError:
        return None
    if enabled and agent == AGENT_CODEX and os.environ.get(CODEX_RELAY_ENV_VAR) == "1":
        print_err(CODEX_RELAY_ROUTING_ERROR)
        return 2
    state = "on" if enabled else "off"
    try:
        unchanged = session_routing_enabled(controls) == enabled
    except (OSError, UnicodeError, ValueError):
        unchanged = False
    if unchanged:
        print_success(_UNCHANGED_REPLY.format(state=state))
        return 0
    # Claude's mod checks this marker itself before it runs a plain off.
    if (
        agent == AGENT_CODEX
        and not enabled
        and not feedback_collected
        and os.environ.get(ISAAC_LAUNCH_MODE_ENV_VAR) == ISAAC_OMNI_LAUNCH_MODE
    ):
        print_err(
            "Smart Router is still on. To turn it off, open Omnigent's model menu in this "
            "session's message composer and switch off Smart Routing."
        )
        return 2
    feedback_required = not enabled and smart_router_feedback_required()
    if feedback_required and len((reason or "").strip()) < 16:
        print_err(
            "Turning Smart Router off requires a reason of at least 16 characters, excluding "
            "surrounding whitespace. Use the Smart Router skill to collect and submit feedback, "
            "or pass a reason with --smart-router-feedback to toggle routing directly. "
            "The direct CLI command does not submit feedback."
        )
        return 2
    try:
        set_session_environment(routing_toggle_values(enabled, agent=agent))
    except RuntimeError as exc:
        metrics.failure(metrics.COMMAND_OPERATION, exc)
        print_err(str(exc))
        return 1
    print_success(_STATE_REPLY.format(state=state))
    return 0


def _parse(argv: list[str]) -> tuple[str, str, str | None, bool]:
    """Split the module invocation into agent, action, reason, and the Omnigent marker."""
    reason = None
    feedback_collected = False
    positional: list[str] = []
    while argv:
        arg = argv.pop(0)
        if arg == "--smart-router-feedback":
            if not argv:
                raise ValueError("missing reason after --smart-router-feedback")
            reason = argv.pop(0)
        elif arg == "--feedback-collected":
            feedback_collected = True
        else:
            positional.append(arg)
    if (
        len(positional) != 2
        or positional[0] not in (AGENT_CLAUDE, AGENT_CODEX)
        or positional[1] not in ("on", "off")
    ):
        raise ValueError("specify claude or codex and on or off")
    agent, action = positional
    return agent, action, reason, feedback_collected


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    try:
        agent, action, reason, feedback_collected = _parse(list(args))
    except ValueError as exc:
        print_err(f"Smart Router session toggle: {exc}.")
        raise SystemExit(2) from None
    result = toggle_session_routing(
        action == "on", reason, agent=agent, feedback_collected=feedback_collected
    )
    if result is None:
        print_err("Smart Router controls are available only inside an agent session.")
        raise SystemExit(1)
    raise SystemExit(result)


if __name__ == "__main__":
    main()
