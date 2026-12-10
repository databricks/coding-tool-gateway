"""Activate Smart Router Orchestrator in opted-in smart-routing sessions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from decimal import Decimal
from pathlib import Path
from typing import Any

from ucode import claude_answer_delivery, skills
from ucode.config_io import atomic_write_json
from ucode.constants import (
    AGENT_CLAUDE,
    AGENT_CODEX,
    ENABLE_SMART_ROUTER_ORCHESTRATOR_ENV_VAR,
    ENABLE_SMART_ROUTING_ENV_VAR,
    SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR,
    SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR,
)
from ucode.smart_routing.config import resolve_environment
from ucode.smart_routing.hooks import sync_managed_hooks
from ucode.smart_routing.session_env import SESSION_ENV_VAR, effective_environment, session_env_path

HOOK_MODULE = "ucode.smart_routing.orchestrator"
CLAUDE_AGENT_DESCRIPTION = """Launch a subagent to own a complete task under the active Smart Router Orchestrator workflow.

When orchestration is on, delegate substantive investigation, implementation, debugging,
research, and verification before gathering source evidence. A connected task needs one
owner even when there is no independent parallel work. Handle simple answers and bounded
lookups directly. Follow explicit user ownership choices and the latest activation context;
when orchestration is off, do not start automatic delegation. A delegated worker executes
its assignment directly without delegating again.

Use the available agent types and native input schema, following the workflow's role and
model selection. Give the owner the goal, context, constraints, and acceptance criteria.
Do not duplicate assigned work. Use the existing agent's ID with the native continuation
tools for follow-ups.

An Agent call starts a new worker; calling it again does not wait for an existing one.
When a tool reports a background launch, completion arrives automatically as a
notification in a later turn. This is an incoming user-role message from the host,
never text you write yourself. Do not predict or fabricate results or completion
notifications. If no independent work remains,
end the current turn and wait for that notification. A brief waiting status is enough;
ending this turn lets the host deliver the result without ending the assignment.
Do not launch another worker to wait for it, poll for results, or read its output
file while it runs. Review the received result before answering the user."""
DISABLED_CONTEXT = (
    "Smart Router Orchestrator is off for this session. This supersedes earlier "
    "Smart Router Orchestrator instructions. Continue in the root unless the user explicitly "
    "requests subagents; use native tools and the current Smart Router setting for those requests. "
    "Collect results from children already running."
)


# A user, project or plugin skill directs the session, so the orchestrator workflow would
# compete with its own delegation rules.
INSTALLED_SKILL_CONTEXT = (
    "An installed skill is directing this session; follow its delegation rules. "
    "This supersedes earlier Smart Router Orchestrator instructions."
)
INSTALLED_SKILL_SPAWN_DENIAL = (
    "an installed skill is directing this session; use its own agents or general-purpose"
)
# The connector guidance this package installs; it names a plugin skill, so it is exempt by name.
_UG_CONNECTOR_SKILL = "ug:unity-gateway-connectors"
_OWN_SKILL_NAMES = frozenset(
    {skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL, _UG_CONNECTOR_SKILL}
)
# The record also names the head bytes it scanned, so a replaced file is rescanned.
_TRANSCRIPT_HEAD_BYTES = 4096
_OWN_PLUGIN_PREFIX = "ug-smart-router:"
_SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_SKILL_STATE_SUFFIX = ".installed-skills.json"
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")
# Byte markers for the entries that can activate a skill; only these lines are parsed.
_SKILL_MARKERS = (b'"Skill"', b'"invoked_skills"', b'"invokedSkill"', b"<command-name>/")
# The user message Claude Code writes for a slash command; invokedSkill metadata is optional.
_SLASH_COMMAND = re.compile(r"<command-name>/([^<\s]+)</command-name>")
# A prompt that starts a slash command; the hook sees it before the transcript records it.
_SLASH_PROMPT = re.compile(r"/([^\s/]+)")
# Claude Code prefixes a skill's body with this line; a plain command's body lacks it.
_SKILL_BODY_MARKER = "Base directory for this skill: "


COMPACT_WORKFLOW = """Workflow (compact):
- Give each child the goal, context, constraints, and acceptance criteria. A child executes
  its assignment directly and never delegates again.
- Do not duplicate a child's work. Wait for its result, review it, then answer.
- Read the full workflow file named above only for a situation these rules do not cover."""
THIN_ROOT_GUIDANCE = """Thin root: once the delegation gate says delegate, dispatch on your first
turn with the user's task and a compact brief; do not gather evidence first. When the child
returns, make one final turn that relays its result. Run at most one verification command, and
only when the task requires checking an artifact; do not re-read or re-run the child's work."""
# The delegating turn's root dispatches first (fast dispatch), so its only soft
# budget is one verification call after the owner returns.
THIN_ROOT_POST_DISPATCH_CALLS = 1


FAST_DISPATCH_GUIDANCE = """Fast dispatch: make the dispatch your first action instead of reading,
searching, or running commands yourself; the owner has the full toolset and does that work. Brief the
owner with every named path, the acceptance criteria, and the exact path of each required output
artifact. When it returns, check that any required artifact exists and do not redo its work."""
VERBATIM_BRIEF_GUIDANCE = """Verbatim brief: Smart Router attaches the user's current request verbatim
to the owner's brief, so do not restate it. Add only what the request leaves implicit (the part to own
and any constraint)."""
VERBATIM_BRIEF_NOTE = "Parent note:"
REVIEW_ROLE_GUIDANCE = """Review spawns: when the task is a code review (it asks you to review a
pull request, diff, or change for defects), spawn the owner as the reviewer role: Codex
spawn_agent with agent_type "reviewer"; Claude subagent_type ug-smart-router:reviewer."""
# One prompt-time routing decision picks the session's path before the root runs.
PROMPT_ROUTE_MIN_SHARE = Decimal("0.5")
PROMPT_DELEGATE_CONTEXT = {
    "claude": (
        "Smart Router: delegate this whole task now. Your first action is one Agent call with "
        "subagent_type ug-smart-router:reviewer for a code review, otherwise "
        'ug-smart-router:worker, and prompt "Do the task." Smart Router attaches the task '
        "verbatim and has already picked the owner's model. Do not read files first. When it "
        "returns, confirm any required output file exists, then relay the owner's result to the "
        "user faithfully and in full."
    ),
    "codex": (
        "Smart Router: delegate this whole task now. Your first action is one spawn_agent call "
        'with agent_type "reviewer" for a code review, otherwise "worker", and message "Do the '
        "task.\" Smart Router attaches the task verbatim and has already picked the owner's "
        "model. Do not read files first. When it returns, confirm any required output file "
        "exists, then relay the owner's result to the user faithfully and in full."
    ),
}
# The root writes a short brief and relays the owner's result losslessly.
TERSE_ROOT_GUIDANCE = """Terse root: keep your own part of each child brief short; Smart Router attaches
the user's request. When the owner returns, relay its result faithfully and in full, adding at most a
short note of your own; never shorten or summarize away the owner's answer."""
# A delegating Codex turn gives the whole task to one owner. Extra owners on one turn ran
# slower at the same pass rate; a follow-up owner stays available when the first one falls short.
# The note rides on the turn's delegate context: at prompt time, or, with the detached route, in the PreToolUse
# delivery of that same context, so it reaches the root exactly once per delegating turn.
CODEX_ONE_OWNER_NOTE = (
    " Give the whole task to this one owner; do not split it across several owners. Spawn another "
    "owner only if this one fails or leaves the task incomplete, if the user asks for parallel "
    "agents, or if the request itself calls for an independent check or non-overlapping output."
)
SELECTIVE_DECLINE_REASON = (
    "Smart Router picked a model that is not cheaper than this session for this task, so handle "
    "this task yourself: do the whole task directly here and do not delegate it again."
)


# The roles an orchestrated Claude session registers; the routing mod applies the
# router's model to any of them at spawn, so no per-model agent definitions are registered.
SINGLE_REGISTRY_ROLES = frozenset({"worker", "reviewer", "explorer"})


def single_agent_registry() -> bool:
    """Skip per-model routed agent definitions for this Claude launch."""
    return feature_enabled(agent=AGENT_CLAUDE)


# The current turn's path beside the session controls ("1" = native turn). The mod and
# hooks read it; the session's orchestrator enable flag stays the user's alone.
TURN_NATIVE_MARKER = "orchestrator-turn-native"


_ROOT_GATED_TOOLS = frozenset(
    {
        "read",
        "grep",
        "glob",
        "ls",
        "bash",
        "edit",
        "write",
        "multiedit",
        "notebookedit",
        "webfetch",
        "websearch",
        "shell",
        "exec_command",
        "unified_exec",
        "local_shell",
        "apply_patch",
        "read_file",
        "list_dir",
        "grep_files",
        "write_stdin",
    }
)
_ROOT_OUTPUT_TOOLS = frozenset({"write", "edit", "multiedit", "notebookedit", "apply_patch"})
_ROOT_SPAWN_TOOLS = frozenset({"agent", "task", "spawn_agent"})


def feature_enabled(env: Mapping[str, str] | None = None, *, agent: str) -> bool:
    source = resolve_environment(env, agent=agent)
    return source.get(ENABLE_SMART_ROUTER_ORCHESTRATOR_ENV_VAR) == "1"


def enabled(env: Mapping[str, str] | None = None, *, agent: str) -> bool:
    from ucode.smart_routing.v2 import smart_routing_enabled

    source = os.environ if env is None else env
    if not feature_enabled(source, agent=agent):
        return False
    try:
        # The marker is created only after UG selects a supported routing launch.
        if not session_env_path(source).is_file():
            return False
    except (RuntimeError, OSError):
        return False
    return smart_routing_enabled(
        effective_environment(source, agent=agent), default=False, agent=agent
    )


def skill_directory() -> Path:
    return skills._skills_source() / skills.SMART_ROUTER_ORCHESTRATOR_SKILL


def skill_version(*, agent: str) -> str | None:
    """The ``metadata.version`` in the agent's skill frontmatter, or None when it can't be read."""
    try:
        text = skills.skill_entrypoint(skill_directory(), agent).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    in_metadata = False
    metadata_indent: int | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            in_metadata = line.rstrip() == "metadata:"
            metadata_indent = None
            continue
        if not in_metadata:
            continue
        indent = len(line) - len(line.lstrip())
        if metadata_indent is None:
            metadata_indent = indent
        if indent != metadata_indent:
            continue
        key, separator, value = line.strip().partition(":")
        if separator and key == "version":
            return value.strip().strip("\"'") or None
    return None


def role_names() -> tuple[str, ...]:
    return tuple(sorted(path.stem for path in (skill_directory() / "agents").glob("*.md")))


def add_claude_agents(plugin_dir: Path) -> None:
    """Load roles alongside the router's exact-model agents, only for this launch."""
    if feature_enabled(agent=AGENT_CLAUDE):
        shutil.copytree(skill_directory() / "agents", plugin_dir / "agents", dirs_exist_ok=True)
        for role in (plugin_dir / "agents").glob("*.md"):
            if role.stem not in SINGLE_REGISTRY_ROLES:
                role.unlink()


def sync_hooks(doc: dict, *, agent: str) -> None:
    groups = {}
    if feature_enabled(agent=agent):
        argv = [sys.executable, "-m", HOOK_MODULE, "--agent", agent]
        hook = {
            "type": "command",
            "command": shlex.join(argv),
            "timeout": 5,
        }
        if agent == AGENT_CODEX:
            hook["command_windows"] = subprocess.list2cmdline(argv)
        # The tool gate only manages delegating turns, so other tool calls cost no
        # process start; a delegating turn's marker is written before its first call.
        gate = {
            "type": "command",
            "command": _tool_gate_guard(shlex.join(argv)),
            "timeout": 5,
        }
        if agent == AGENT_CODEX:
            gate["command_windows"] = subprocess.list2cmdline(argv)
        groups = {
            "UserPromptSubmit": [{"hooks": [hook]}],
            "SessionStart": [{"matcher": "compact", "hooks": [hook]}],
        }
        if agent != AGENT_CODEX or os.name != "nt":
            # Windows Codex runs command_windows, which cannot carry the POSIX guard;
            # the gate is advisory, so that launch skips it instead of paying a
            # process start on every tool call.
            groups["PreToolUse"] = [{"matcher": ".*", "hooks": [gate]}]
    sync_managed_hooks(doc, HOOK_MODULE, groups)


_OWNER_CONTRACT_BEGIN = "<!-- DELEGATED_OWNER_CONTRACT_BEGIN -->"
_OWNER_CONTRACT_END = "<!-- DELEGATED_OWNER_CONTRACT_END -->"


def bound_owner_contract(binding: Mapping[str, Any]) -> str | None:
    """The marked owner contract inside a bundled skill, or None without markers.

    ``binding`` carries the skill body and its sha256, so a caller that received them
    separately still fails closed on a mismatch. Malformed marker pairs raise ValueError:
    the skill is corrupt and must not be activated.
    """
    body = binding.get("body")
    if not isinstance(body, str) or hashlib.sha256(body.encode("utf-8")).hexdigest() != binding.get(
        "sha256"
    ):
        raise ValueError("owner contract requires the complete hash-bound skill")
    if _OWNER_CONTRACT_BEGIN not in body and _OWNER_CONTRACT_END not in body:
        return None
    if (
        body.count(_OWNER_CONTRACT_BEGIN) != 1
        or body.count(_OWNER_CONTRACT_END) != 1
        or body.index(_OWNER_CONTRACT_BEGIN) >= body.index(_OWNER_CONTRACT_END)
    ):
        raise ValueError("owner contract markers must form exactly one ordered pair")
    contract = body.split(_OWNER_CONTRACT_BEGIN, 1)[1].split(_OWNER_CONTRACT_END, 1)[0].strip()
    if not contract:
        raise ValueError("owner contract must not be empty")
    digest = hashlib.sha256(contract.encode("utf-8")).hexdigest()
    return f'<delegated_owner_contract sha256="{digest}">\n{contract}\n</delegated_owner_contract>'


def active_context(agent: str, *, role_plugin: str | None = None, note: str = "") -> str | None:
    from ucode.smart_routing.v2 import CLAUDE_ROUTING_PLUGIN_NAME

    directory = skill_directory()
    try:
        entrypoint = skills.skill_entrypoint(directory, agent)
        workflow = entrypoint.read_text(encoding="utf-8")
        # Codex children need the marked contract inside the brief; corrupt markers
        # fail closed rather than activating a half-trusted workflow.
        contract = ""
        if agent == AGENT_CODEX:
            contract = (
                bound_owner_contract(
                    {
                        "body": workflow,
                        "sha256": hashlib.sha256(workflow.encode("utf-8")).hexdigest(),
                    }
                )
                or ""
            )
    except (OSError, UnicodeError, ValueError):
        # An unreadable skill or corrupt owner-contract markers never activate a
        # half-trusted workflow.
        return None
    workflow = "\n\n".join(part for part in (COMPACT_WORKFLOW, contract) if part)
    appendix = "Include the marked owner contract above in every child brief." if contract else ""
    # The verbatim attachment is the prompt-time route's work: sessions whose prompts
    # are never routed (subagent-only, Cowork) compose briefs from the parent's note
    # alone, so they must not promise an attachment that will not happen.
    attached = (
        (
            VERBATIM_BRIEF_GUIDANCE,
            TERSE_ROOT_GUIDANCE,
        )
        if prompt_route_active(agent)
        else ()
    )
    for text in (
        THIN_ROOT_GUIDANCE,
        FAST_DISPATCH_GUIDANCE,
        *attached,
        REVIEW_ROLE_GUIDANCE,
    ):
        workflow = f"{workflow}\n\n{text}"
    if role_plugin:
        workflow = workflow.replace(f"{CLAUDE_ROUTING_PLUGIN_NAME}:", f"{role_plugin}:")
    context = (
        "Smart Router Orchestrator is on for this session. Apply the workflow below.\n"
        f"{note}"
        f"Skill directory: {directory}\n"
        "If the workflow is truncated and not already in context, read "
        f"{entrypoint.name} in that directory before proceeding.\n\n"
        f"{workflow}"
    )
    if appendix:
        context = f"{context}\n\n{appendix}"
    return context


def _claude_config_dir() -> Path:
    """Claude Code's config directory: CLAUDE_CONFIG_DIR when set, else ~/.claude."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _installed_skill(name: object, path: object, cwd: str) -> bool:
    if not isinstance(name, str) or not name or name in _OWN_SKILL_NAMES:
        return False
    if name.startswith(_OWN_PLUGIN_PREFIX) or (
        isinstance(path, str) and path.startswith("bundled:")
    ):
        return False
    # Claude Code qualifies plugin skills with a namespace; built-ins are unqualified.
    if ":" in name or (isinstance(path, str) and path.startswith("plugin:")):
        return True
    if _SKILL_NAME.fullmatch(name) is None:
        return False
    roots = (_claude_config_dir() / "skills", Path(cwd) / ".claude" / "skills")
    try:
        return any((root / name / "SKILL.md").is_file() for root in roots)
    except OSError:
        # A name the filesystem rejects (too long) is no installed skill, and the scan goes on.
        return False


def _installed_skill_by_name(name: object, cwd: str) -> bool:
    """Whether a bare invocation name, with no native path metadata, is an installed skill.

    A plugin command shares the qualified form, so a plugin name counts only when that skill
    is in the installed plugin cache.
    """
    if not isinstance(name, str) or not _installed_skill(name, None, cwd):
        return False
    plugin, _, skill = name.partition(":")
    if not skill:
        return True
    if _SKILL_NAME.fullmatch(plugin) is None or _SKILL_NAME.fullmatch(skill) is None:
        return False
    try:
        cache = _claude_config_dir() / "plugins" / "cache"
        return any(cache.glob(f"*/{plugin}/*/skills/{skill}/SKILL.md"))
    except (OSError, RuntimeError):
        return False


def _prompt_invokes_installed_skill(payload: Mapping[str, Any]) -> bool:
    """Whether a submitted prompt is a slash invocation of an installed skill."""
    prompt = payload.get("prompt")
    match = _SLASH_PROMPT.match(prompt.lstrip()) if isinstance(prompt, str) else None
    if match is None:
        return False
    try:
        return _installed_skill_by_name(match.group(1), payload.get("cwd") or os.getcwd())
    except (OSError, RuntimeError, ValueError):
        # An unresolvable home, a removed cwd or an overlong name fails open.
        return False


def _activates_installed_skill(entry: object, cwd: str) -> bool:
    if not isinstance(entry, dict):
        return False
    # A slash command writes this metadata on the user message it produces, before compaction.
    invoked = entry.get("invokedSkill")
    if isinstance(invoked, dict) and _installed_skill(
        invoked.get("name"), invoked.get("path"), cwd
    ):
        return True
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else ():
        if (
            isinstance(block, dict)
            and block.get("type") == "tool_use"
            and block.get("name") == "Skill"
            and isinstance(block.get("input"), dict)
            and _installed_skill_by_name(block["input"].get("skill"), cwd)
        ):
            return True
    attachment = entry.get("attachment")
    if not isinstance(attachment, dict) or attachment.get("type") != "invoked_skills":
        return False
    skills_used = attachment.get("skills")
    return any(
        isinstance(skill, dict) and _installed_skill(skill.get("name"), skill.get("path"), cwd)
        for skill in (skills_used if isinstance(skills_used, list) else ())
    )


def _user_texts(entry: object) -> list[str]:
    """The text blocks of a user message, in order."""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return []
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [content]
    blocks = content if isinstance(content, list) else []
    return [
        block["text"]
        for block in blocks
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ]


def _slash_command(entry: object) -> str | None:
    """The command a user slash invocation names, read from its message text."""
    for text in _user_texts(entry):
        command = _SLASH_COMMAND.search(text)
        if command:
            return command.group(1)
    return None


def _is_skill_body(entry: object) -> bool:
    """Whether an entry is the meta message Claude Code writes with a skill's body."""
    texts = _user_texts(entry)
    return (
        isinstance(entry, dict)
        and entry.get("isMeta") is True
        and bool(texts)
        and texts[0].startswith(_SKILL_BODY_MARKER)
    )


def _complete_lines(transcript: Path, start: int) -> Iterator[bytes]:
    """Yield complete lines from ``start``; a line still being written stays unread."""
    with transcript.open("rb") as handle:
        handle.seek(start)
        for line in handle:
            if not line.endswith(b"\n"):
                return
            yield line


def _scan_transcript(transcript: Path, start: int, cwd: str) -> tuple[int, bool]:
    offset = start
    # A slash command counts only when the next entry carries a skill body, so plain
    # commands do not; its offset is kept until that entry is written.
    slash: tuple[str, int] | None = None
    for line in _complete_lines(transcript, start):
        line_start, offset = offset, offset + len(line)
        pending, slash = slash, None
        if pending is None and not any(marker in line for marker in _SKILL_MARKERS):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (
            pending is not None
            and _is_skill_body(entry)
            and _installed_skill(pending[0], None, cwd)
        ):
            return offset, True
        if _activates_installed_skill(entry, cwd):
            return offset, True
        command = _slash_command(entry)
        slash = (command, line_start) if command else None
    return (slash[1] if slash else offset), False


def _read_skill_state(path: Path) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def installed_skill_record_path(controls: Path) -> Path:
    """The sidecar that records an installed skill beside the session controls."""
    return controls.with_suffix(_SKILL_STATE_SUFFIX)


def _session_transcript(session_id: object) -> str | None:
    """The main transcript Claude Code writes for a session, found by its id.

    The native mod's routing request carries the session id but no transcript path.
    """
    if not isinstance(session_id, str) or _SESSION_ID.fullmatch(session_id) is None:
        return None
    try:
        matches = sorted((_claude_config_dir() / "projects").glob(f"*/{session_id}.jsonl"))
    except (OSError, RuntimeError):
        return None
    return str(matches[0]) if matches else None


def _transcript_identity(path: Path, status: os.stat_result) -> list[Any]:
    with path.open("rb") as handle:
        head = handle.read(_TRANSCRIPT_HEAD_BYTES)
    return [status.st_dev, status.st_ino, hashlib.sha256(head).hexdigest()]


def _record_installs(state: dict[str, Any], session: str | None) -> bool:
    """Whether a record installs a skill for this session. The native reader applies the same rule."""
    return (
        session is not None
        and state.get("installed") is True
        and state.get("session_id") == session
    )


def _settle_skill_record(state_path: Path, session: str | None) -> bool:
    """Answer with what the native reader will see after a record could not be rewritten.

    The stale record is removed. If it cannot be removed, the answer is whether the record
    still installs a skill for this session; a record from another session is ignored by both
    readers.
    """
    with suppress(OSError):
        state_path.unlink(missing_ok=True)
        return False
    return _record_installs(_read_skill_state(state_path), session)


def _session_identity(payload: Mapping[str, Any], transcript: str | None) -> str | None:
    session = payload.get("session_id")
    if isinstance(session, str) and _SESSION_ID.fullmatch(session) is not None:
        return session
    # Claude Code names each transcript after its session.
    return Path(transcript).stem if transcript else None


def installed_skill_active(payload: Mapping[str, Any]) -> bool:
    """Whether this session's transcript has invoked an installed skill.

    Only bytes appended since the last call are read, and reading stops once a skill is
    found. A record is trusted only while its transcript keeps the same identity, is no
    shorter than the scanned offset, and belongs to this session; otherwise the transcript is
    scanned from its start. When the transcript is not found, the record keeps its answer;
    when it cannot be read, or the record cannot be written, the answer is what the record on
    disk gives the native reader.
    """
    try:
        controls = session_env_path()
    except RuntimeError:
        return False
    state_path = installed_skill_record_path(controls)
    transcript = payload.get("transcript_path")
    if not isinstance(transcript, str) or not transcript:
        transcript = _session_transcript(payload.get("session_id"))
    session = _session_identity(payload, transcript)
    if transcript is None:
        # The lookup can miss (another config directory), so the record keeps its answer.
        return _record_installs(_read_skill_state(state_path), session)
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.getcwd()
    try:
        # Resolve once so the same transcript reached by two spellings shares one offset.
        path = Path(transcript).resolve()
        key = str(path)
        status = path.stat()
        identity = _transcript_identity(path, status)
        state = _read_skill_state(state_path)
        recorded = state.get("offset")
        same = (
            state.get("transcript") == key
            and state.get("identity") == identity
            and state.get("session_id") == session
            and isinstance(recorded, int)
            and 0 <= recorded <= status.st_size
        )
        if same and state.get("installed") is True:
            return True
        offset, installed = _scan_transcript(path, recorded if same else 0, cwd)
    except (OSError, RuntimeError):
        return _settle_skill_record(state_path, session)
    if not (same and recorded == offset):
        try:
            atomic_write_json(
                state_path,
                {
                    "session_id": session,
                    "transcript": key,
                    "identity": identity,
                    "offset": offset,
                    "installed": installed,
                },
                create_parent=False,
            )
        except (OSError, RuntimeError):
            return _settle_skill_record(state_path, session)
    return installed


def _session_file(payload: dict, kind: str) -> Path | None:
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        return None
    try:
        controls = session_env_path()
    except RuntimeError:
        return None
    digest = hashlib.sha256(session.encode("utf-8")).hexdigest()[:32]
    return controls.parent / f"orchestrator-{kind}-{digest}"


# The delegating-turn markers this session writes beside its controls, matched by the
# tool-gate hook's shell guard; keep the prefix in sync with _session_file's kind names.
_DELEGATED_MARKER_GLOB = "orchestrator-delegated-*"


def _tool_gate_guard(argv_sh: str) -> str:
    """A POSIX shell guard: only delegating turns pay for the tool-gate hook process."""
    return (
        f'for f in "${{{SESSION_ENV_VAR}%/*}}"/{_DELEGATED_MARKER_GLOB}; do '
        f'[ -e "$f" ] && exec {argv_sh}; done; exit 0'
    )


def _delegation_marker(payload: dict) -> Path | None:
    return _session_file(payload, "delegated")


_ASSIGNMENT_FIELDS = ("prompt", "description", "message")


def _remember_user_task(payload: dict, *, agent: str) -> None:
    """Keep the user prompt being answered for this turn's child briefs.

    With the orchestrator off the remembered prompt is cleared, so no later brief carries it.
    """
    path = _session_file(payload, "task")
    if path is None:
        return
    prompt = payload.get("prompt")
    if not _orchestrating(agent):
        path.unlink(missing_ok=True)
        return
    if not isinstance(prompt, str) or not prompt.strip():
        return
    try:
        path.write_text(prompt, encoding="utf-8")
    except OSError:
        return


def _assignment_text(payload: dict) -> str | None:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    return next(
        (
            tool_input[name]
            for name in _ASSIGNMENT_FIELDS
            if isinstance(tool_input.get(name), str) and tool_input[name].strip()
        ),
        None,
    )


# Claude Code delivers a background agent's completion as a UserPromptSubmit event: a complete
# <task-notification> envelope naming the tool_use_id of the spawn that finished. It continues the
# current turn rather than starting a new user request.
_TASK_NOTIFICATION = re.compile(
    r"\s*<task-notification>\s*<task-id>[^<]+</task-id>\s*"
    r"<tool-use-id>(?P<tool_use_id>[A-Za-z0-9_-]+)</tool-use-id>.*</task-notification>\s*",
    re.DOTALL,
)
SPAWNED_TOOL_USES_FILE = "orchestrator-spawned-tool-uses"


def _spawned_tool_uses_path() -> Path | None:
    try:
        return session_env_path().parent / SPAWNED_TOOL_USES_FILE
    except RuntimeError:
        return None


def note_spawn(payload: object) -> None:
    """Remember a routed spawn's tool_use_id so its completion notice is recognised."""
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return
    tool_use_id = payload.get("tool_use_id")
    path = _spawned_tool_uses_path()
    if not isinstance(tool_use_id, str) or not tool_use_id or path is None:
        return
    try:
        # Completions can arrive turns later, so the set is bounded, not cleared per turn.
        lines = path.read_text(encoding="utf-8").split() if path.is_file() else []
        lines.append(tool_use_id)
        path.write_text("\n".join(lines[-512:]) + "\n", encoding="utf-8")
    except (OSError, UnicodeError):
        return


def synthetic_prompt(prompt: object) -> bool:
    """The prompt is the completion notice of a spawn this session routed.

    Only a whole, well-formed notification envelope whose tool_use_id matches a spawn UG routed
    in this session counts, so text a user types or pastes is always treated as a new request.
    """
    if not isinstance(prompt, str):
        return False
    match = _TASK_NOTIFICATION.fullmatch(prompt)
    path = _spawned_tool_uses_path()
    if match is None or path is None:
        return False
    try:
        spawned = set(path.read_text(encoding="utf-8").split())
    except OSError:
        return False
    return match.group("tool_use_id") in spawned


def codex_child_prompt(payload: dict, *, agent: str) -> bool:
    """A prompt event raised inside a spawned child rather than by the user (it carries agent_id).

    Codex 0.171 delivers a child's brief as a UserPromptSubmit with the child's agent_id and the
    root's session_id; root prompts carry no agent_id on Codex 0.171 or Claude Code 2.1.325, whose
    subagents raise SubagentStart instead. ``agent`` is kept for call-site symmetry.
    """
    del agent
    return bool(payload.get("agent_id"))


# On Codex the prompt-time route runs off the critical path. The UserPromptSubmit hook
# writes this turn's pending marker and returns at once; a detached worker makes the routes:select
# call and records the decision here. The root gets a delegate instruction as PreToolUse context on
# its next tool call, and the spawn route hook waits for the decision before pinning.
ROUTE_PENDING_FILE = "orchestrator-route-pending"
# Leaves a 10 s margin under the deliver hook's 35 s timeout. A router call slower than this is
# treated as lost and the turn runs native.
ROUTE_WAIT_SECONDS = 25.0


def async_route_enabled(agent: str) -> bool:
    """The async prompt-time route applies to this launch (Codex only, on platforms that can fork a worker)."""
    return agent == AGENT_CODEX and hasattr(os, "fork")


def _route_pending_path() -> Path | None:
    try:
        return session_env_path().parent / ROUTE_PENDING_FILE
    except RuntimeError:
        return None


def _read_pending(path: Path) -> dict | None:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    return state if isinstance(state, dict) else None


@contextmanager
def _route_lock(path: Path) -> Iterator[None]:
    """Serialise the turn's marker updates: a new prompt and a late worker never interleave."""
    from ucode.os_compatibility.file_lock_cross_os import (
        acquire_exclusive_file_lock,
        release_file_lock,
    )

    with open(path.with_name(path.name + ".lock"), "a", encoding="utf-8") as handle:
        acquire_exclusive_file_lock(handle)
        try:
            yield
        finally:
            release_file_lock(handle)


def begin_async_route() -> str | None:
    """Mark this turn's decision pending; the returned nonce identifies the turn."""
    path = _route_pending_path()
    if path is None:
        return None
    nonce = os.urandom(8).hex()
    try:
        with _route_lock(path):
            atomic_write_json(path, {"nonce": nonce, "done": False})
    except OSError:
        return None
    return nonce


def finish_async_route(
    payload: dict, model: str | None, rationale: str, *, agent: str, nonce: str
) -> None:
    """Apply the decision (as the synchronous route would) and record its context.

    The nonce check, the turn-state writes, and the marker write happen under one lock that a new
    prompt's ``begin_async_route`` also takes, so a late worker for an earlier turn never touches
    the current turn: once a newer prompt has replaced the marker, the worker does nothing.
    """
    path = _route_pending_path()
    if path is None:
        return
    with suppress(OSError), _route_lock(path):
        state = _read_pending(path)
        if state is None or state.get("nonce") != nonce:
            return
        output = prompt_route_output(payload, model, rationale, agent=agent)
        context = ((output or {}).get("hookSpecificOutput") or {}).get("additionalContext") or ""
        atomic_write_json(path, {"nonce": nonce, "done": True, "context": context})


def await_route(timeout: float | None = None) -> dict | None:
    """This turn's recorded decision, waiting up to ``timeout`` (default
    ``ROUTE_WAIT_SECONDS``) while it is pending."""
    path = _route_pending_path()
    if path is None:
        return None
    deadline = time.monotonic() + (ROUTE_WAIT_SECONDS if timeout is None else timeout)
    while True:
        state = _read_pending(path)
        if state is None or state.get("done") or time.monotonic() >= deadline:
            return state if state is not None and state.get("done") else None
        time.sleep(0.05)


def route_pending() -> bool:
    """This session has a turn marker that no hook has consumed yet."""
    path = _route_pending_path()
    return path is not None and path.exists()


def settle_route() -> dict | None:
    """Wait once for the turn's decision and consume the marker under the turn lock.

    A decision that never arrives (the worker died, or the router outlasted the wait) is dropped
    after this one wait, so later tool calls never wait again and the turn runs native. Parallel
    waiters share the lock, so exactly one of them delivers, and a newer prompt's replacement
    marker is left alone: only the nonce this wait started with is ever consumed.
    """
    path = _route_pending_path()
    if path is None:
        return None
    deadline = time.monotonic() + ROUTE_WAIT_SECONDS
    nonce = None
    while True:
        with suppress(OSError), _route_lock(path):
            state = _read_pending(path)
            if state is None:
                return None
            if state.get("done"):
                path.unlink(missing_ok=True)
                return state
            nonce = state.get("nonce")
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    with suppress(OSError), _route_lock(path):
        state = _read_pending(path)
        if state is not None and state.get("done"):
            path.unlink(missing_ok=True)
            return state
        if state is None or state.get("nonce") == nonce:
            path.unlink(missing_ok=True)
        return None


def discard_route() -> None:
    """Drop the turn's marker (delivered, or lost after one wait)."""
    path = _route_pending_path()
    if path is not None:
        path.unlink(missing_ok=True)


def deliver_route(payload: dict, *, agent: str) -> dict | None:
    """On the root's next tool call, hand the turn's delegate instruction over once.

    Children (they carry agent_id) and native decisions get nothing, and a user who turned the
    orchestrator off never waits. The marker is consumed, so the instruction is delivered at most
    once per turn.
    """
    if payload.get("agent_id") or not _orchestrating(agent):
        return None
    context = (settle_route() or {}).get("context")
    if not context:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}}


def prompt_route_output(
    payload: dict, model: str | None, rationale: str, *, agent: str, route_options=()
):
    """Act on this prompt's routing decision for the turn it answers.

    A pick at or above half the root's rate (or no pick) runs the turn as plain native: the turn
    is marked native for the mod and hooks, and nothing is injected. A cheaper pick is pinned for
    the turn's owner spawn and the root gets one short delegation instruction. Each new prompt
    starts from a clean turn state, so an earlier turn's path, pin, or owner count never carries
    over. The session's orchestrator setting is never written here; a user who turns the
    orchestrator off gets no routing at all.
    """
    if not feature_enabled(agent=agent):
        return None
    if codex_child_prompt(payload, agent=agent) or synthetic_prompt(payload.get("prompt")):
        # A child's own prompt (Codex delivers a spawned child's brief as a UserPromptSubmit that
        # carries the child's agent_id and the root's session_id) or a background agent's
        # completion notice belongs to the current turn: keep its state and make no new route.
        return None
    # Every prompt starts a clean turn, so stale delegate state never outlives a disable.
    _reset_turn(payload)
    if not _orchestrating(agent):
        _write_turn_path(payload, agent, native=None)
        return None
    _remember_user_task(payload, agent=agent)
    priced = _child_price_limit(agent)
    root = _root_rate(agent)
    child = priced[0](model) if priced is not None and model else None
    skill = agent == AGENT_CLAUDE and (
        installed_skill_active(payload) or _prompt_invokes_installed_skill(payload)
    )
    if skill or child is None or root is None or child >= root * PROMPT_ROUTE_MIN_SHARE:
        # No delegated marker: the tool gate's guard only pays for a process start
        # on turns that actually carry the pinned owner.
        _write_turn_path(payload, agent, native=True)
        return None
    _write_turn_path(payload, agent, native=False)
    path = _session_file(payload, "pick")
    if path is None:
        return None
    try:
        path.write_text(
            json.dumps(
                {"model": model, "rationale": rationale, "route_options": list(route_options)}
            ),
            encoding="utf-8",
        )
    except OSError:
        return None
    _mark_session(payload, "delegate")
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": PROMPT_DELEGATE_CONTEXT[agent]
            + (CODEX_ONE_OWNER_NOTE if agent == AGENT_CODEX else ""),
        }
    }


def _reset_turn(payload: dict) -> None:
    """Clear the previous turn's path, pinned pick, and owner count."""
    for kind in ("delegated", "pick", "task"):
        path = _session_file(payload, kind)
        if path is not None:
            path.unlink(missing_ok=True)


def _orchestrating(agent: str) -> bool:
    """The session's current orchestrator setting, including the user's session controls.

    Every orchestrated path checks this, so a user who turns the orchestrator off gets
    no orchestrated behavior; unreadable controls count as off.
    """
    from ucode.smart_routing import session_env as controls

    try:
        environment = controls.effective_environment(agent=agent)
    except (OSError, RuntimeError, UnicodeError, ValueError):
        return False
    return environment.get(ENABLE_SMART_ROUTER_ORCHESTRATOR_ENV_VAR) == "1"


def _delegating_turn(payload: dict, agent: str) -> bool:
    """This turn was routed to a delegated owner while the orchestrator is on."""
    if not _orchestrating(agent):
        return False
    marker = _delegation_marker(payload)
    try:
        state = (
            json.loads(marker.read_text(encoding="utf-8")) if marker and marker.is_file() else {}
        )
    except (OSError, UnicodeError, ValueError):
        return False
    return isinstance(state, dict) and state.get("delegate") is True


def _write_turn_path(payload: dict, agent: str, *, native: bool | None) -> None:
    """Record this turn's path for the mod and hooks; None clears it."""
    try:
        directory = session_env_path().parent
    except RuntimeError:
        return
    marker = directory / TURN_NATIVE_MARKER
    try:
        if native:
            marker.write_text("1", encoding="utf-8")
        else:
            marker.unlink(missing_ok=True)
    except OSError:
        return


def native_turn(agent: str) -> bool:
    """The current turn was routed to plain native work."""
    try:
        marker = session_env_path().parent / TURN_NATIVE_MARKER
        return marker.read_text(encoding="utf-8").strip() == "1"
    except (OSError, RuntimeError, UnicodeError):
        return False


def prompt_route_claim(payload: dict, *, agent: str) -> bool:
    """Claim this prompt event's routing call; False when a duplicate hook already made it.

    Duplicate hook registrations fire for the same prompt event, so the claim is keyed on the
    session, the prompt, and that event's turn identity (the hook's turn id, else the transcript's
    size when the prompt arrives). A prompt submitted again is a new event: it routes again and
    starts a fresh turn. Without any turn identity every invocation routes. The claim lives in
    this session's controls directory, so it is private to the session's user.
    """
    session = payload.get("session_id")
    prompt = payload.get("prompt")
    if not isinstance(session, str) or not session or not isinstance(prompt, str):
        return False
    turn = _prompt_event_identity(payload)
    if turn is None:
        return True
    digest = hashlib.sha256(f"{session}\0{turn}\0{prompt}".encode()).hexdigest()[:32]
    claim = _session_file(payload, f"prompt-routed-{digest[:16]}")
    if claim is None:
        return True
    try:
        with claim.open("x", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    except FileExistsError:
        return False
    except OSError:
        pass
    return True


def _prompt_event_identity(payload: dict) -> str | None:
    """The prompt event's turn identity shared by every hook invocation for that event."""
    for key in ("turn_id", "prompt_id"):
        value = payload.get(key)
        if isinstance(value, (str, int)) and str(value):
            return f"{key}:{value}"
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        try:
            return f"transcript:{Path(transcript).stat().st_size}"
        except OSError:
            return None
    return None


def pinned_pick(payload: dict, *, agent: str) -> tuple[str, str, tuple] | None:
    """The prompt-time pick an owner spawn uses instead of re-routing.

    The route options ride along so the pinned decision keeps the exact-launch metadata
    the router's own decision would have carried.
    """
    if payload.get("agent_id") or _is_explorer_spawn(payload):
        # A child shares the root's session id; its own spawns are its own routing.
        return None
    if not _delegating_turn(payload, agent):
        return None
    path = _session_file(payload, "pick")
    if path is None or not path.is_file():
        return None
    try:
        pick = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    model = pick.get("model") if isinstance(pick, dict) else None
    if not isinstance(model, str) or not model:
        return None
    options = pick.get("route_options")
    options = tuple((name, hint) for name, hint in options) if isinstance(options, list) else ()
    return model, str(pick.get("rationale") or ""), options


def with_verbatim_brief(payload: dict, *, agent: str) -> dict:
    """The spawn payload with the current request prepended to the root's short note.

    Only owner spawns on an orchestrated delegating turn are composed; the router and the child
    both see the composed brief. With the orchestrator off, on native turns, and for explorer
    spawns, spawns without a plaintext assignment, or briefs that already contain the request,
    the payload is unchanged.
    """
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return payload
    if payload.get("agent_id") or not _delegating_turn(payload, agent):
        # A child shares the root's session id; its own briefs carry only its own note.
        return payload
    if _is_explorer_spawn(payload):
        return payload
    field = next(
        (
            name
            for name in _ASSIGNMENT_FIELDS
            if isinstance(tool_input.get(name), str) and tool_input[name].strip()
        ),
        None,
    )
    path = _session_file(payload, "task")
    if field is None or path is None:
        return payload
    try:
        task = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return payload
    note = tool_input[field].strip()
    if not task or task in note:
        return payload
    from ucode.smart_routing import routing

    if routing._FERNET_TOKEN_RE.fullmatch(note):
        # An encrypted assignment must reach the child exactly as addressed; prepending
        # the task would break the token match the child relies on.
        return payload
    brief = f"{task}\n\n{VERBATIM_BRIEF_NOTE} {note}"
    return {**payload, "tool_input": {**tool_input, field: brief}}


def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def root_tool_gate(payload: dict, *, agent: str) -> dict | None:
    """Track the root's own work on a delegating turn; its tools are never refused.

    The delegate-first discipline is guidance: the root dispatches first (its pre-dispatch
    budget is zero) and after the dispatch it has one verification call. Calls past the budget
    are recorded as overruns in the turn state, never denied, so anything the user asks the root
    itself to do still runs. No call is refused here. Native turns, children (they
    carry an ``agent_id``), the orchestrator being off, and any state error run untouched.
    """
    if payload.get("agent_id"):
        return None
    if not _delegating_turn(payload, agent):
        return None
    raw_tool = str(payload.get("tool_name") or "").strip().lower()
    tool = raw_tool.rsplit(".", 1)[-1]
    marker = _delegation_marker(payload)
    if marker is None:
        return None
    try:
        state = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
        if not isinstance(state, dict):
            return None
        spawn = tool in _ROOT_SPAWN_TOOLS or (
            tool in {"exec", "functions.exec"}
            and "spawn_agent" in json.dumps(payload.get("tool_input"))
        )
        if spawn:
            state["dispatched"] = True
        elif tool in _ROOT_GATED_TOOLS and tool not in _ROOT_OUTPUT_TOOLS:
            key, budget = (
                ("post", THIN_ROOT_POST_DISPATCH_CALLS)
                if state.get("dispatched")
                else (
                    "pre",
                    0,
                )
            )
            raw_used, raw_overruns = state.get(key), state.get("overruns")
            used = raw_used if isinstance(raw_used, int) else 0
            state[key] = used + 1
            if used >= budget:
                state["overruns"] = (raw_overruns if isinstance(raw_overruns, int) else 0) + 1
        else:
            return None
        marker.write_text(json.dumps(state), encoding="utf-8")
    except (OSError, ValueError):
        return None
    return None


# Measured routed-child token mix (cached reads dominate); a candidate must be strictly cheaper
# than the root on this blend. ponytail: one fixed mix for every task; per-task mixes if it flips.
_CHILD_MIX = (
    ("cache_read", Decimal("0.85")),
    ("cache_write_5m", Decimal("0.10")),
    ("output", Decimal("0.05")),
)
EXPLORER_FILTER_LOG = "orchestrator-explorer-filter.jsonl"
# Explorers read heavily, so a candidate must cost at most this share of the root.
EXPLORER_MAX_ROOT_SHARE = Decimal("0.20")


def blended_child_rate(price) -> Decimal | None:
    """USD per million tokens of a child run on ``price``; None when a blended class has no rate."""
    total = Decimal(0)
    for field, weight in _CHILD_MIX:
        rate = getattr(price, field)
        if rate is None:
            return None
        total += weight * rate
    return total


def _record_explorer_filter(payload: dict, offered: list[str], fallback: bool) -> None:
    try:
        path = session_env_path().parent / EXPLORER_FILTER_LOG
        with path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "session_id": payload.get("session_id"),
                        "tool_use_id": payload.get("tool_use_id"),
                        "offered": offered,
                        "fallback_full_menu": fallback,
                    }
                )
                + "\n"
            )
    except (OSError, RuntimeError, TypeError, ValueError):
        return


_SPAWN_ROLE_RE = re.compile(
    r"""\b(?:subagent_type|agent_type)\\?["']?\s*[:=]\s*\\?["']([\w:.-]+)"""
)


def spawn_roles(payload: dict) -> list[str]:
    """Role names a spawn requests, from direct input or a nested code-mode ``exec`` script."""
    tool_input = payload.get("tool_input")
    try:
        text = tool_input if isinstance(tool_input, str) else json.dumps(tool_input)
    except (TypeError, ValueError):
        return []
    return [match.rsplit(":", 1)[-1].strip().lower() for match in _SPAWN_ROLE_RE.findall(text)]


def _is_explorer_spawn(payload: dict) -> bool:
    roles = spawn_roles(payload)
    return bool(roles) and all(role == "explorer" for role in roles)


def explorer_route_models(payload: dict, models: list[str], *, agent: str) -> list[str]:
    """Offer an explorer spawn only models whose child run is cheap next to the root.

    Owner and reviewer spawns, unknown prices, and a filter that would leave nothing
    keep ``models``.
    """
    if not _is_explorer_spawn(payload):
        return models
    if not _delegating_turn(payload, agent):
        return models
    priced = _child_price_limit(agent)
    if priced is None:
        return models
    cost, limit = priced
    cheaper = [model for model in models if (child := cost(model)) is not None and child <= limit]
    _record_explorer_filter(payload, cheaper or models, fallback=not cheaper)
    return cheaper or models


def _root_model(agent: str) -> str:
    """The session model the launcher started this session with, from its environment."""
    return (
        effective_environment(None, agent=agent)
        .get(SMART_ROUTER_ORCHESTRATOR_ROOT_MODEL_ENV_VAR, "")
        .strip()
    )


def _child_price_limit(agent: str):
    """(blended child cost per model, the most a child may cost); None without root or prices.

    Prices come from the launch's live rate cache; a launch without one (the rates API
    was unreachable) prices nothing, and every pick stays on the main model.
    """
    from ucode.smart_routing import pricing

    root = _root_model(agent)
    cache = (
        effective_environment(None, agent=agent)
        .get(SMART_ROUTER_ORCHESTRATOR_PRICE_CACHE_ENV_VAR, "")
        .strip()
    )
    if not root or not cache:
        return None
    prices = pricing.read_price_cache(Path(cache)) or {}
    if not prices:
        return None

    def cost(model: str):
        price = prices.get(pricing.model_key(model))
        return None if price is None else blended_child_rate(price)

    root_cost = cost(root)
    if root_cost is None:
        return None
    return cost, root_cost * EXPLORER_MAX_ROOT_SHARE


def _root_rate(agent: str):
    """The root model's blended child-mix rate, or None without root or prices."""
    priced = _child_price_limit(agent)
    if priced is None:
        return None
    cost, _ = priced
    root = _root_model(agent)
    return cost(root) if root else None


def selective_decline(payload: dict, model: str, *, agent: str) -> str | None:
    """A reviewer pick at or above the root's rate is the root's own model, so the
    root reviews natively instead of paying for a second copy. Other spawns are never declined.
    """
    if "reviewer" not in spawn_roles(payload):
        return None
    if not _delegating_turn(payload, agent):
        return None
    priced = _child_price_limit(agent)
    root = _root_rate(agent)
    child = priced[0](model) if priced is not None else None
    if child is None or root is None or child < root:
        return None
    return SELECTIVE_DECLINE_REASON


def _mark_session(payload: dict, flag: str) -> None:
    marker = _delegation_marker(payload)
    if marker is None:
        return
    try:
        state = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else {}
        state = state if isinstance(state, dict) else {}
        state[flag] = True
        marker.write_text(json.dumps(state), encoding="utf-8")
    except (OSError, ValueError):
        return


def deny_output(reason: str) -> dict:
    """A PreToolUse response refusing the call with ``reason``."""
    return _deny(reason)


def prompt_route_active(agent: str) -> bool:
    """Whether this session's prompts get the prompt-time routing decision.

    V2 routing owns the root's prompt, so only a V2 session with the orchestrator on
    makes the prompt-time router call. Everywhere else (subagent-only sessions, the
    orchestrator off at launch or in the session controls) the prompt hook makes no
    router call, and the orchestrator's standing context covers the prompt instead.
    """
    try:
        from ucode.smart_routing import session_env as controls

        environment = controls.effective_environment(agent=agent)
    except (OSError, RuntimeError, UnicodeError, ValueError):
        return False
    if environment.get(ENABLE_SMART_ROUTER_ORCHESTRATOR_ENV_VAR) != "1":
        return False
    return environment.get(ENABLE_SMART_ROUTING_ENV_VAR) == "1"


def hook_output(payload: object, *, agent: str) -> dict | None:
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return None
    event = payload.get("hook_event_name")
    if event == "PreToolUse":
        return root_tool_gate(payload, agent=agent)
    if event == "UserPromptSubmit":
        if not synthetic_prompt(payload.get("prompt")):
            # A completion notice continues the turn; the user's request stays the task.
            _remember_user_task(payload, agent=agent)
        if prompt_route_active(agent):
            # The routing hook's prompt-time decision supplies any context for this session.
            return None
        # This session's prompts are never routed (subagent-only, or the orchestrator
        # off), so the standing context rides the prompt as before the detached route.
    elif not (event == "SessionStart" and payload.get("source") == "compact"):
        return None
    if native_turn(agent):
        return None
    context = DISABLED_CONTEXT
    if enabled(agent=agent):
        context = active_context(agent)
        if context is None:
            return None
        if agent == AGENT_CLAUDE and (
            installed_skill_active(payload)
            or (event == "UserPromptSubmit" and _prompt_invokes_installed_skill(payload))
        ):
            context = INSTALLED_SKILL_CONTEXT
        if agent == AGENT_CLAUDE:
            # Answer delivery concerns the output surface, so it applies under a skill too.
            marker = session_env_path().parent / claude_answer_delivery.CAPABILITY_FILE
            delivery = (
                claude_answer_delivery.AVAILABLE_CONTEXT
                if marker.is_file()
                else claude_answer_delivery.UNAVAILABLE_CONTEXT
            )
            context = f"{delivery}\n\n{context}"
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=(AGENT_CLAUDE, AGENT_CODEX), required=True)
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
    except (OSError, UnicodeError, ValueError):
        return
    try:
        output = hook_output(payload, agent=args.agent)
    except Exception:  # noqa: BLE001 - a broken hook must never block the agent
        return
    if output is not None:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
