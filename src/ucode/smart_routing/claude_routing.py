"""Claude Code smart-routing hook helpers.

Claude-specific configuration on top of the shared
:mod:`ucode.smart_routing.routing` core: the spawn-tool detector, the subagent
notice, and the artifact paths. :mod:`ucode.smart_routing.v2` builds the requests.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from ucode.config_io import APP_DIR
from ucode.smart_routing import routing, session_log

# Claude Code's subagent-spawn tool (renamed Task -> Agent); match both.
SPAWN_AGENT_TOOL_NAMES = ("agent", "task")
CANARY_PATH = APP_DIR / "claude-smart-routing-canary.json"
AUDIT_PATH = APP_DIR / "claude-smart-routing-audit.jsonl"
DECISIONS_PATH = APP_DIR / "claude-smart-routing-decisions.jsonl"
SUBAGENT_NOTICE_CONFIG = routing.SubagentNoticeConfig(
    name_field="subagent_type",
    prompt_field="prompt",
    display_model_mapper=routing.unwrap_anthropic_gateway_model,
    leading_newline=True,
)


# Claude Code CLI options that consume a following value (from `claude --help`);
# their values must not be mistaken for the seed prompt. Options whose value is
# optional (`-c`/`-d`/`-r`/`-w`) are intentionally omitted — treating them as
# booleans is safe here (we only skip the flag, never a following positional).
CLAUDE_VALUE_OPTIONS = frozenset(
    {
        "-n",
        "--name",
        "-m",
        "--model",
        "--add-dir",
        "--agent",
        "--agents",
        "--allowed-tools",
        "--disallowed-tools",
        "--tools",
        "--append-system-prompt",
        "--system-prompt",
        "--betas",
        "--debug-file",
        "--effort",
        "--fallback-model",
        "--file",
        "--input-format",
        "--output-format",
        "--json-schema",
        "--max-budget-usd",
        "--mcp-config",
        "--permission-mode",
        "--plugin-dir",
        "--plugin-url",
        "--remote-control-session-name-prefix",
        "--session-id",
        "--setting-sources",
        "--settings",
    }
)


def is_spawn_agent_tool(tool_name: Any) -> bool:
    """Return whether a hook payload names Claude Code's subagent spawn tool."""
    if not isinstance(tool_name, str):
        return False
    return tool_name.strip().lower() in SPAWN_AGENT_TOOL_NAMES


# Hooks run on every spawn and transcripts grow unbounded, so only the tail is read.
TRANSCRIPT_TAIL_BYTES = 2 * 1024 * 1024
# The router needs the user's latest intent, not a pasted document; this stays well
# inside server request limits while covering real instructions.
MAX_USER_INSTRUCTION_CHARS = 8192
_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
# Harness wrappers that arrive as user-type entries but carry no user intent.
_HARNESS_PREFIXES = (
    "<command-name>",
    "<command-message>",
    "<local-command-stdout>",
    "<task-notification>",
    "[Request interrupted",
)


# session_id arrives from outside this module; only a UUID-like run of hex digits
# and dashes may become a path, so separators and glob metacharacters never do.
_SESSION_ID_RE = re.compile(r"[0-9a-fA-F-]{1,128}")


def _session_transcript_path(session_id: Any) -> str | None:
    """The session transcript derived from its id, or None.

    The native mod's spawn payload carries no ``transcript_path``, but Claude
    stores transcripts at ``<config dir>/projects/<munged cwd>/<session id>.jsonl``.
    The munged cwd is unknown, so the projects tree is globbed; session ids are
    unique, so at most one file matches.
    """
    if not isinstance(session_id, str):
        return None
    session_id = session_id.strip()
    if not _SESSION_ID_RE.fullmatch(session_id):
        return None
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    try:
        for match in (Path(config_dir) / "projects").glob(f"*/{session_id}.jsonl"):
            return str(match)
    except OSError:
        return None
    return None


def latest_user_instruction(payload: dict[str, Any]) -> str | None:
    """The human's most recent message in the hook's session transcript, or None.

    Reads only the transcript tail and keeps only the user's own words: tool
    results, meta and compact summaries, subagent (sidechain) turns, and harness
    wrappers are skipped, and system-reminder blocks are stripped. Nested
    subagent transcripts hold only sidechain entries, so they yield None instead
    of mistaking a parent's task text for the user's message. Any failure omits
    the field; routing must never break on this.
    """
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        path = _session_transcript_path(payload.get("session_id"))
        if path is None:
            return None
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            end = handle.tell()
            handle.seek(max(0, end - TRANSCRIPT_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        text = _user_message_text(line)
        if text:
            return text[:MAX_USER_INSTRUCTION_CHARS]
    return None


def _user_message_text(line: str) -> str | None:
    """Return the user-authored text of one transcript entry, or None."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return None
    if entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("isSidechain"):
        return None
    message = entry.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    if isinstance(content, list):
        blocks = [block for block in content if isinstance(block, dict)]
        # A tool_result block marks the turn as a tool reply, not user words.
        if not blocks or any(block.get("type") == "tool_result" for block in blocks):
            return None
        text = "\n".join(block["text"] for block in blocks if isinstance(block.get("text"), str))
    elif isinstance(content, str):
        text = content
    else:
        return None
    text = _SYSTEM_REMINDER_RE.sub("", text).strip()
    if not text or any(text.startswith(prefix) for prefix in _HARNESS_PREFIXES):
        return None
    return text


def record_session_start(payload: dict[str, Any]) -> None:
    """Write a canary proving Claude Code trusted and ran the routing hooks."""
    routing.record_session_start(CANARY_PATH, payload)


def record_subagent_start(payload: dict[str, Any]) -> dict[str, Any]:
    """Append the model Claude Code actually selected for a routed subagent."""
    return routing.record_subagent_start(DECISIONS_PATH, AUDIT_PATH, payload)


def clear_routing_artifacts() -> None:
    """Remove ucode-owned routing canary, audit, decision, and session log files."""
    routing.clear_artifacts((CANARY_PATH, AUDIT_PATH, DECISIONS_PATH))
    session_log.clear_logs()
