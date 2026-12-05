"""Protocol-aware deterministic Mock LLM Engine for unity-gateway CI.

Supports Anthropic Messages, OpenAI Responses, OpenAI Chat Completions, and
Google Gemini wire protocols (both streaming SSE and non-streaming JSON).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit


def classify_inference_endpoint(method: str, path: str) -> str | None:
    """Return the LLM inference protocol name for an HTTP request, or None for control-plane."""
    if method.upper() != "POST":
        return None
    base_path = urlsplit(path).path.rstrip("/")
    if base_path.endswith("/v1/messages/count_tokens"):
        return "anthropic_count_tokens"
    if base_path.endswith("/v1/messages"):
        return "anthropic_messages"
    if base_path.endswith("/responses") and ("/ai-gateway/" in base_path or "/v1/" in base_path):
        return "openai_responses"
    if base_path.endswith("/chat/completions"):
        return "openai_chat_completions"
    if ":streamGenerateContent" in base_path:
        return "gemini_stream"
    if ":generateContent" in base_path:
        return "gemini_generate"
    return None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    namespace: str | None = None
    tool_type: str = "function"

    @property
    def property_names(self) -> list[str]:
        props = self.parameters.get("properties")
        return list(props.keys()) if isinstance(props, dict) else []


@dataclass(frozen=True)
class ToolCallRecord:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResultRecord:
    call_id: str
    tool_name: str
    content: str


@dataclass(frozen=True)
class TurnContext:
    protocol: str
    path: str
    model: str
    stream: bool
    user_messages: list[str]
    system_text: str
    tools: list[ToolSpec]
    tool_calls_made: list[ToolCallRecord]
    tool_results: list[ToolResultRecord]
    raw_payload: dict[str, Any] = field(default_factory=dict)

    @property
    def latest_user_prompt(self) -> str:
        for msg in reversed(self.user_messages):
            stripped = msg.strip()
            if stripped:
                return stripped
        return ""

    @property
    def first_user_prompt(self) -> str:
        for msg in self.user_messages:
            stripped = msg.strip()
            if stripped:
                return stripped
        return ""

    @property
    def all_user_text(self) -> str:
        return "\n".join(m for m in self.user_messages if m.strip())

    def tool_by_name(self, name: str) -> ToolSpec | None:
        for tool in self.tools:
            if tool.name == name:
                return tool
        lower = name.lower()
        for tool in self.tools:
            if tool.name.lower() == lower:
                return tool
        return None


@dataclass(frozen=True)
class PlannedToolCall:
    name: str
    arguments: dict[str, Any]
    call_id: str = field(default_factory=lambda: f"call_{uuid.uuid4().hex[:16]}")
    namespace: str | None = None
    tool_type: str = "function"
    custom_input: str | None = None


@dataclass(frozen=True)
class Action:
    text: str | None = None
    tool_calls: list[PlannedToolCall] = field(default_factory=list)
    rule: str = "default"


@dataclass(frozen=True)
class MockResponse:
    status_code: int
    headers: list[tuple[str, str]]
    body: bytes
    summary: dict[str, Any]


def _extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type")
                if btype in ("text", "input_text", "output_text"):
                    text = block.get("text")
                    if isinstance(text, str):
                        parts.append(text)
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


def _safe_json_loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


_PRESERVED_REMINDER_TAGS = (
    "<agent-message",
    "<task-notification>",
    "<teammate-message",
    "<cross-session-message",
)


def _strip_system_reminders(text: str) -> str:
    if any(tag in text for tag in _PRESERVED_REMINDER_TAGS):
        # Preserve background subagent reports and SendMessage deliveries inside <system-reminder>.
        return re.sub(
            r"<system-reminder>((?:(?!</system-reminder>).)*?)</system-reminder>",
            lambda m: (
                m.group(1) if any(tag in m.group(1) for tag in _PRESERVED_REMINDER_TAGS) else ""
            ),
            text,
            flags=re.DOTALL,
        ).strip()
    return re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip()


def _extract_async_subagent_handback(text: str) -> str | None:
    """Extract a background subagent's final answer from Claude/Codex async notifications."""
    if "<subagent_notification>" in text:
        m = re.search(
            r"<subagent_notification>(.*?)</subagent_notification>", text, flags=re.DOTALL
        )
        if m:
            raw = m.group(1).strip()
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    status = obj.get("status")
                    if isinstance(status, dict) and isinstance(status.get("completed"), str):
                        return status["completed"].strip()
                    for key in ("result", "output", "message", "summary"):
                        if isinstance(obj.get(key), str) and obj[key].strip():
                            return obj[key].strip()
            except json.JSONDecodeError:
                if raw:
                    return raw
    if "<agent_message" in text:
        am_matches = list(
            re.finditer(r"<agent_message[^>]*>(.*?)</agent_message>", text, flags=re.DOTALL)
        )
        if am_matches:
            body = am_matches[-1].group(1).strip()
            payload_m = re.search(r"(?m)^Payload:\s*\n(.+)$", body, flags=re.DOTALL)
            if payload_m and payload_m.group(1).strip():
                return payload_m.group(1).strip()
            if body:
                return body
    if "<agent-message" not in text and "<task-notification>" not in text:
        return None
    report_matches = list(
        re.finditer(
            r"The report follows:\s*(.*?)(?:</agent-message>|$)",
            text,
            flags=re.DOTALL,
        )
    )
    if report_matches:
        lines = [line.strip() for line in report_matches[-1].group(1).splitlines() if line.strip()]
        if lines:
            return "\n".join(lines)
    result_matches = list(re.finditer(r"<result>(.*?)</result>", text, flags=re.DOTALL))
    if result_matches:
        res_text = result_matches[-1].group(1).strip()
        if res_text and "delivered to you as a message" not in res_text:
            return res_text
    return None


def _is_skill_continuation_text(text: str) -> bool:
    stripped = _strip_system_reminders(text)
    return stripped.startswith("Base directory for this skill:")


def _parse_anthropic(path: str, payload: dict[str, Any]) -> TurnContext:
    model = str(payload.get("model") or "claude-mock")
    stream = bool(payload.get("stream", False))
    system_text = _extract_text_from_content(payload.get("system", ""))

    tools: list[ToolSpec] = []
    for item in payload.get("tools") or []:
        if isinstance(item, dict) and item.get("name"):
            tools.append(
                ToolSpec(
                    name=str(item["name"]),
                    description=str(item.get("description") or ""),
                    parameters=item.get("input_schema")
                    if isinstance(item.get("input_schema"), dict)
                    else {},
                )
            )

    user_messages: list[str] = []
    skill_continuations: list[str] = []
    tool_calls_made: list[ToolCallRecord] = []
    tool_results: list[ToolResultRecord] = []
    call_id_to_name: dict[str, str] = {}

    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        content = msg.get("content")
        if role == "user":
            if isinstance(content, str):
                cleaned = _strip_system_reminders(content)
                if _is_skill_continuation_text(content):
                    skill_continuations.append(cleaned)
                elif cleaned:
                    user_messages.append(cleaned)
                    # New user turn: isolate tool history to the current turn.
                    tool_calls_made = []
                    tool_results = []
                    skill_continuations = []
            elif isinstance(content, list):
                text_parts: list[str] = []
                had_tool_result = False
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "tool_result":
                        had_tool_result = True
                        cid = str(block.get("tool_use_id") or "")
                        tool_results.append(
                            ToolResultRecord(
                                call_id=cid,
                                tool_name=call_id_to_name.get(cid, ""),
                                content=_extract_text_from_content(block.get("content", "")),
                            )
                        )
                    elif btype == "text":
                        text = block.get("text")
                        if isinstance(text, str):
                            text_parts.append(text)
                joined = "\n".join(text_parts)
                cleaned = _strip_system_reminders(joined)
                if had_tool_result:
                    # Resumed subagent receiving a follow-up SendMessage alongside SubagentHandback tool_result.
                    if (
                        cleaned
                        and not _is_skill_continuation_text(joined)
                        and tool_results
                        and tool_results[-1].tool_name == "SubagentHandback"
                    ):
                        user_messages.append(cleaned)
                        tool_calls_made = []
                        tool_results = []
                        skill_continuations = []
                    elif cleaned:
                        # Claude injects "Base directory for this skill: ..." alongside tool_result.
                        skill_continuations.append(cleaned)
                        if tool_results and tool_results[-1].tool_name.lower() == "skill":
                            last = tool_results[-1]
                            tool_results[-1] = ToolResultRecord(
                                call_id=last.call_id,
                                tool_name=last.tool_name,
                                content=f"{last.content}\n{cleaned}",
                            )
                elif _is_skill_continuation_text(joined):
                    skill_continuations.append(cleaned)
                    if tool_results and tool_results[-1].tool_name.lower() == "skill":
                        last = tool_results[-1]
                        tool_results[-1] = ToolResultRecord(
                            call_id=last.call_id,
                            tool_name=last.tool_name,
                            content=f"{last.content}\n{cleaned}",
                        )
                elif cleaned:
                    user_messages.append(cleaned)
                    tool_calls_made = []
                    tool_results = []
                    skill_continuations = []
        elif role == "assistant" and isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    cid = str(block.get("id") or "")
                    name = str(block.get("name") or "")
                    call_id_to_name[cid] = name
                    tool_calls_made.append(
                        ToolCallRecord(
                            call_id=cid,
                            name=name,
                            arguments=_safe_json_loads(block.get("input")),
                        )
                    )

    if skill_continuations:
        system_text = (system_text + "\n" + "\n".join(skill_continuations)).strip()

    return TurnContext(
        protocol="anthropic_messages",
        path=path,
        model=model,
        stream=stream,
        user_messages=user_messages,
        system_text=system_text,
        tools=tools,
        tool_calls_made=tool_calls_made,
        tool_results=tool_results,
        raw_payload=payload,
    )


def _parse_additional_tools_item(item: dict[str, Any]) -> list[ToolSpec]:
    """Parse Codex responses-lite `additional_tools` entries (including `namespace` groups)."""
    parsed: list[ToolSpec] = []
    for entry in item.get("tools") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "namespace":
            ns_name = str(entry.get("name") or "") or None
            for sub in entry.get("tools") or []:
                if not isinstance(sub, dict) or not sub.get("name"):
                    continue
                params = sub.get("parameters")
                parsed.append(
                    ToolSpec(
                        name=str(sub["name"]),
                        description=str(sub.get("description") or ""),
                        parameters=params if isinstance(params, dict) else {},
                        namespace=ns_name,
                        tool_type=str(sub.get("type") or "function"),
                    )
                )
        elif entry.get("name"):
            params = entry.get("parameters")
            parsed.append(
                ToolSpec(
                    name=str(entry["name"]),
                    description=str(entry.get("description") or ""),
                    parameters=params if isinstance(params, dict) else {},
                    namespace=None,
                    tool_type=str(entry.get("type") or "function"),
                )
            )
    return parsed


def _codex_responses_lite_tools(
    combined_text: str, *, existing_tools: list[ToolSpec]
) -> list[ToolSpec]:
    """Implicit Codex toolset when x-openai-internal-codex-responses-lite omits `tools`."""
    specs = list(existing_tools)
    existing_names = {t.name for t in specs}
    if "exec_command" not in existing_names:
        specs.append(
            ToolSpec(
                name="exec_command",
                description="Run a shell command",
                parameters={"type": "object", "properties": {"cmd": {"type": "string"}}},
            )
        )
    # Only synthesize legacy bare spawn_agent/wait when no `additional_tools` namespace declared them
    # AND multi-agent collaboration is active (e.g. Codex 0.171.0+, not 0.156.0).
    if not existing_tools and (
        "spawn_agent" in combined_text
        or "multi_agent" in combined_text
        or "subagent" in combined_text.lower()
    ):
        specs.extend(
            [
                ToolSpec(
                    name="spawn_agent",
                    description="Spawn a subagent",
                    parameters={
                        "type": "object",
                        "properties": {
                            "prompt": {"type": "string"},
                            "message": {"type": "string"},
                        },
                    },
                    namespace="collaboration" if "collaboration" in combined_text else None,
                ),
                ToolSpec(
                    name="wait_agent" if "wait_agent" in combined_text else "wait",
                    description="Wait for spawned subagents",
                    parameters={"type": "object", "properties": {"ids": {"type": "array"}}},
                    namespace="collaboration" if "collaboration" in combined_text else None,
                ),
            ]
        )
    for srv_match in re.finditer(
        r"(?i)([A-Za-z0-9_.-]+)\s+MCP\s+server'?s\s+([A-Za-z0-9_.-]+)\s+tool",
        combined_text,
    ):
        srv, tool_leaf = srv_match.group(1), srv_match.group(2)
        mcp_name = f"mcp__{srv}__{tool_leaf}"
        if mcp_name not in existing_names:
            specs.append(
                ToolSpec(
                    name=mcp_name,
                    description=f"MCP tool {tool_leaf} on {srv}",
                    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
                )
            )
    return specs


def _parse_openai_responses(
    path: str, payload: dict[str, Any], headers: dict[str, str] | None = None
) -> TurnContext:
    model = str(payload.get("model") or "gpt-mock")
    stream = bool(payload.get("stream", False))
    system_text = str(payload.get("instructions") or "")

    tools: list[ToolSpec] = []
    for item in payload.get("tools") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "namespace":
            tools.extend(_parse_additional_tools_item({"tools": [item]}))
            continue
        name = item.get("name")
        if not name and isinstance(item.get("function"), dict):
            name = item["function"].get("name")
        if not name and item.get("type") in ("local_shell", "shell"):
            name = str(item["type"])
        if name:
            params = item.get("parameters")
            if not isinstance(params, dict) and isinstance(item.get("function"), dict):
                params = item["function"].get("parameters")
            tools.append(
                ToolSpec(
                    name=str(name),
                    description=str(item.get("description") or ""),
                    parameters=params if isinstance(params, dict) else {},
                )
            )

    user_messages: list[str] = []
    tool_calls_made: list[ToolCallRecord] = []
    tool_results: list[ToolResultRecord] = []
    call_id_to_name: dict[str, str] = {}
    saw_assistant_or_tool = False

    raw_input = payload.get("input")
    if isinstance(raw_input, str):
        user_messages.append(raw_input)
    elif isinstance(raw_input, list):
        for item in raw_input:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            role = item.get("role")
            if itype == "additional_tools":
                tools.extend(_parse_additional_tools_item(item))
            elif itype == "agent_message":
                # Codex 0.171.0+ multi_agent_v2 inter-agent message item (parent->child or child->parent).
                am_text = _extract_text_from_content(item.get("content", "")) or str(
                    item.get("message") or item.get("text") or ""
                )
                author = str(item.get("author") or item.get("from") or "")
                recipient = str(item.get("recipient") or item.get("to") or "")
                if am_text.strip():
                    is_child_handback = (
                        "Message Type: FINAL_ANSWER" in am_text
                        or (bool(author) and bool(recipient) and author.startswith(f"{recipient}/"))
                        or (bool(author) and author != "/root" and recipient == "/root")
                    )
                    if is_child_handback:
                        user_messages.append(
                            f'<agent_message from="{author}">{am_text.strip()}</agent_message>'
                        )
                    else:
                        user_messages.append(am_text.strip())
                    tool_calls_made = []
                    tool_results = []
                    saw_assistant_or_tool = False
            elif itype == "function_call":
                saw_assistant_or_tool = True
                cid = str(item.get("call_id") or item.get("id") or "")
                name = str(item.get("name") or "")
                call_id_to_name[cid] = name
                tool_calls_made.append(
                    ToolCallRecord(
                        call_id=cid,
                        name=name,
                        arguments=_safe_json_loads(item.get("arguments")),
                    )
                )
            elif itype == "custom_tool_call":
                saw_assistant_or_tool = True
                cid = str(item.get("call_id") or item.get("id") or "")
                name = str(item.get("name") or "exec")
                call_id_to_name[cid] = name
                tool_calls_made.append(
                    ToolCallRecord(
                        call_id=cid,
                        name=name,
                        arguments={"input": str(item.get("input") or "")},
                    )
                )
            elif itype == "local_shell_call":
                saw_assistant_or_tool = True
                cid = str(item.get("call_id") or item.get("id") or "")
                call_id_to_name[cid] = "local_shell"
                action_obj = item.get("action") if isinstance(item.get("action"), dict) else {}
                tool_calls_made.append(
                    ToolCallRecord(
                        call_id=cid,
                        name="local_shell",
                        arguments=dict(action_obj),
                    )
                )
            elif itype in (
                "function_call_output",
                "local_shell_call_output",
                "custom_tool_call_output",
            ):
                cid = str(item.get("call_id") or "")
                out_raw = item.get("output", "")
                out_text = (
                    out_raw
                    if isinstance(out_raw, str)
                    else _extract_text_from_content(out_raw) or json.dumps(out_raw)
                )
                default_name = (
                    "local_shell"
                    if itype == "local_shell_call_output"
                    else ("exec" if itype == "custom_tool_call_output" else "")
                )
                tool_results.append(
                    ToolResultRecord(
                        call_id=cid,
                        tool_name=call_id_to_name.get(cid, default_name),
                        content=out_text,
                    )
                )
            elif role == "assistant":
                saw_assistant_or_tool = True
            elif role == "user":
                text = _extract_text_from_content(item.get("content", ""))
                cleaned = _strip_system_reminders(text)
                if cleaned:
                    # Skip Codex's injected AGENTS.md / XML boilerplate items.
                    if cleaned.startswith(
                        (
                            "# AGENTS.md",
                            "<environment_context>",
                            "<permissions",
                            "<collaboration_mode>",
                            "<user_instructions>",
                            "<INSTRUCTIONS>",
                            "<app-context>",
                            "<personality_spec>",
                            "<turn_aborted>",
                            "<skill>",
                            "<realtime_context>",
                        )
                    ):
                        system_text = (system_text + "\n" + cleaned).strip()
                    elif user_messages and not saw_assistant_or_tool:
                        # Multiple consecutive user items in the same turn (e.g. prompt + hook context).
                        user_messages[-1] = f"{user_messages[-1]}\n{cleaned}"
                    else:
                        user_messages.append(cleaned)
                        tool_calls_made = []
                        tool_results = []
                        saw_assistant_or_tool = False
            elif role in ("system", "developer"):
                text = _extract_text_from_content(item.get("content", ""))
                if text:
                    system_text = (system_text + "\n" + text).strip()

    # Codex responses-lite omits `tools` on the wire when talking to GPT-5.6/6.1 Sol models
    # (`x-openai-internal-codex-responses-lite` or `tool_choice` without `tools`).
    lower_headers = {k.lower(): v for k, v in (headers or {}).items()}
    is_responses_lite = "tools" not in payload and (
        "x-openai-internal-codex-responses-lite" in lower_headers
        or payload.get("tool_choice") == "auto"
    )
    if is_responses_lite:
        tools = _codex_responses_lite_tools(
            f"{system_text}\n" + "\n".join(user_messages),
            existing_tools=tools,
        )

    return TurnContext(
        protocol="openai_responses",
        path=path,
        model=model,
        stream=stream,
        user_messages=user_messages,
        system_text=system_text,
        tools=tools,
        tool_calls_made=tool_calls_made,
        tool_results=tool_results,
        raw_payload=payload,
    )


def _parse_openai_chat(path: str, payload: dict[str, Any]) -> TurnContext:
    model = str(payload.get("model") or "gpt-mock")
    stream = bool(payload.get("stream", False))

    tools: list[ToolSpec] = []
    for item in payload.get("tools") or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = fn.get("name")
        if name:
            params = fn.get("parameters")
            tools.append(
                ToolSpec(
                    name=str(name),
                    description=str(fn.get("description") or ""),
                    parameters=params if isinstance(params, dict) else {},
                )
            )

    user_messages: list[str] = []
    system_parts: list[str] = []
    tool_calls_made: list[ToolCallRecord] = []
    tool_results: list[ToolResultRecord] = []
    call_id_to_name: dict[str, str] = {}

    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "user":
            text = _extract_text_from_content(msg.get("content", ""))
            cleaned = _strip_system_reminders(text)
            if cleaned:
                user_messages.append(cleaned)
                tool_calls_made = []
                tool_results = []
        elif role in ("system", "developer"):
            text = _extract_text_from_content(msg.get("content", ""))
            if text:
                system_parts.append(text)
        elif role == "assistant":
            for tc in msg.get("tool_calls") or []:
                if isinstance(tc, dict):
                    cid = str(tc.get("id") or "")
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    name = str(fn.get("name") or "")
                    call_id_to_name[cid] = name
                    tool_calls_made.append(
                        ToolCallRecord(
                            call_id=cid,
                            name=name,
                            arguments=_safe_json_loads(fn.get("arguments")),
                        )
                    )
        elif role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            tool_results.append(
                ToolResultRecord(
                    call_id=cid,
                    tool_name=str(msg.get("name") or call_id_to_name.get(cid, "")),
                    content=_extract_text_from_content(msg.get("content", "")),
                )
            )

    return TurnContext(
        protocol="openai_chat_completions",
        path=path,
        model=model,
        stream=stream,
        user_messages=user_messages,
        system_text="\n".join(system_parts),
        tools=tools,
        tool_calls_made=tool_calls_made,
        tool_results=tool_results,
        raw_payload=payload,
    )


def _parse_gemini(protocol: str, path: str, payload: dict[str, Any]) -> TurnContext:
    parsed_url = urlsplit(path)
    match = re.search(r"/models/([^/:]+):", parsed_url.path)
    model = match.group(1) if match else "gemini-mock"
    qs = parse_qs(parsed_url.query)
    stream = protocol == "gemini_stream" or qs.get("alt") == ["sse"]

    system_text = ""
    sys_inst = payload.get("systemInstruction") or payload.get("system_instruction")
    if isinstance(sys_inst, dict):
        system_text = "\n".join(
            str(p.get("text"))
            for p in sys_inst.get("parts") or []
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        )

    tools: list[ToolSpec] = []
    for tgroup in payload.get("tools") or []:
        if not isinstance(tgroup, dict):
            continue
        decls = tgroup.get("functionDeclarations") or tgroup.get("function_declarations") or []
        for fn in decls:
            if isinstance(fn, dict) and fn.get("name"):
                params = fn.get("parameters") or fn.get("parametersJsonSchema") or {}
                tools.append(
                    ToolSpec(
                        name=str(fn["name"]),
                        description=str(fn.get("description") or ""),
                        parameters=params if isinstance(params, dict) else {},
                    )
                )

    user_messages: list[str] = []
    tool_calls_made: list[ToolCallRecord] = []
    tool_results: list[ToolResultRecord] = []

    for content in payload.get("contents") or []:
        if not isinstance(content, dict):
            continue
        role = content.get("role", "user")
        text_parts: list[str] = []
        had_func_resp = False
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if isinstance(part.get("text"), str):
                text_parts.append(part["text"])
            fc = part.get("functionCall") or part.get("function_call")
            if isinstance(fc, dict) and fc.get("name"):
                cid = str(fc.get("id") or f"call_{len(tool_calls_made) + 1}")
                tool_calls_made.append(
                    ToolCallRecord(
                        call_id=cid,
                        name=str(fc["name"]),
                        arguments=_safe_json_loads(fc.get("args")),
                    )
                )
            fr = part.get("functionResponse") or part.get("function_response")
            if isinstance(fr, dict):
                had_func_resp = True
                name = str(fr.get("name") or "")
                resp_val = fr.get("response", "")
                content_str = resp_val if isinstance(resp_val, str) else json.dumps(resp_val)
                tool_results.append(
                    ToolResultRecord(
                        call_id=str(fr.get("id") or ""),
                        tool_name=name,
                        content=content_str,
                    )
                )
        if role == "user" and text_parts and not had_func_resp:
            cleaned = _strip_system_reminders("\n".join(text_parts))
            if cleaned:
                user_messages.append(cleaned)
                tool_calls_made = []
                tool_results = []

    return TurnContext(
        protocol=protocol,
        path=path,
        model=model,
        stream=stream,
        user_messages=user_messages,
        system_text=system_text,
        tools=tools,
        tool_calls_made=tool_calls_made,
        tool_results=tool_results,
        raw_payload=payload,
    )


# ---------------------------------------------------------------------------
# Behavior Planner
# ---------------------------------------------------------------------------

_READ_TOOL_NAMES = (
    "Read",
    "read_file",
    "view_file",
    "view",
    "read",
    "fs_read_file",
    "read_text_file",
    "ReadFile",
)
_SHELL_TOOL_NAMES = (
    "exec_command",
    "shell_command",
    "local_shell",
    "shell",
    "Bash",
    "bash",
    "powershell",
    "run_command",
    "run_in_terminal",
    "execute_command",
)
_SUBAGENT_TOOL_NAMES = ("Agent", "Task", "spawn_agent", "task")
_WAIT_TOOL_NAMES = ("wait", "wait_agent")


def _find_tool(ctx: TurnContext, preferred_names: tuple[str, ...]) -> ToolSpec | None:
    for name in preferred_names:
        tool = ctx.tool_by_name(name)
        if tool is not None:
            return tool
    return None


def _clean_file_tool_output(raw: str) -> str:
    """Strip line-number formatting or JSON envelopes from file-read / shell tool results."""
    text = raw.strip("\r\n")
    if not text.strip():
        return ""
    # Unwrap JSON envelope e.g. {"output": "...", "content": "..."}
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                for key in ("content", "output", "stdout", "text", "result"):
                    if isinstance(obj.get(key), str) and obj[key].strip():
                        text = obj[key].strip()
                        break
        except json.JSONDecodeError:
            pass
    # Strip Codex exec_command metadata headers ("Chunk ID: ...\nOutput:\n...")
    output_marker = re.search(r"(?m)^Output:\s*\n", text)
    if output_marker:
        text = text[output_marker.end() :].strip()
    # Strip trailing system-reminder tags (preserve trailing tab on empty cat -n line!)
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip(
        "\r\n"
    )
    # Strip line-number prefixes like "     1→foo" or "1\tfoo" or "1: foo" (and empty numbered lines like "     2→")
    lines = text.splitlines()
    cleaned_lines: list[str] = []
    for line in lines:
        if re.fullmatch(r"\s*\d+(?:→|\t|\|\s?)\s*", line):
            continue
        cleaned = re.sub(r"^\s*\d+(?:→|\t|\|\s?)", "", line)
        cleaned_lines.append(cleaned)
    result = "\n".join(cleaned_lines).strip()
    return result


def _extract_file_path_from_prompt(prompt: str) -> str | None:
    """Extract a target file path from FileTask / Cowork / skill prompts."""
    # Claude Skill tool injects "Base directory for this skill: <dir>" followed by "/reference(s)/..."
    base_dir_match = re.search(
        r"(?i)base\s+directory\s+for\s+this\s+skill:\s*([^\r\n]+)",
        prompt,
    )
    if base_dir_match:
        base_dir = base_dir_match.group(1).strip().rstrip("/\\")
        rel_match = re.search(r"/?(references?/[A-Za-z0-9_.-]+\.(?:txt|md|json))", prompt)
        if rel_match:
            sep = "\\" if "\\" in base_dir else "/"
            return f"{base_dir}{sep}{rel_match.group(1).replace('/', sep)}"

    # Codex inlines skill path like "<path>/SKILL.md" alongside "reference/fixture-facts.md"
    skill_md_match = re.search(r"((?:[A-Za-z]:\\|/)[^\r\n`'\"]+?)[/\\]SKILL\.md", prompt)
    if skill_md_match:
        rel_match = re.search(r"\b(references?/[A-Za-z0-9_.-]+\.(?:txt|md|json))\b", prompt)
        if rel_match:
            base_dir = skill_md_match.group(1).strip().rstrip("/\\")
            sep = "\\" if "\\" in base_dir else "/"
            return f"{base_dir}{sep}{rel_match.group(1).replace('/', sep)}"

    patterns = (
        # Quoted path (supports spaces and extensionless fixture files like `...-value`)
        r"(?i)read\s+(?:the\s+)?(?:local\s+)?file\s+[`'\"]([^`'\"\r\n]+\.(?:txt|md|json|yaml|yml|py))[`'\"]",
        r"(?i)read\s+(?:the\s+)?(?:local\s+)?file\s+([^\r\n`'\"]+\.(?:txt|md|json|yaml|yml|py))(?=\s+using\b|\s+in\b|\s*$|[.,;:])",
        r'(?i)\bread\s+"((?:/|[A-Za-z]:\\)[^"\r\n]+)"',
        r"(?i)(?:use\s+the\s+read\s+tool\s+to\s+read|open|inspect)\s+[`'\"]?([^\s`'\"]+\.(?:txt|md|json|yaml|yml|py))[`'\"]?",
        r"((?:[A-Za-z]:\\|/)[^\r\n`'\"]*?input-[A-Za-z0-9_-]+\.txt)",
        r"((?:[A-Za-z]:\\|/)[^\s`'\"]+\.(?:txt|md|json))",
        r"\b(input-[A-Za-z0-9_-]+\.txt)\b",
        r"\b(input\.txt)\b",
        r"\b(references?/[A-Za-z0-9_.-]+\.(?:md|txt|json))\b",
    )
    for pat in patterns:
        matches = list(re.finditer(pat, prompt))
        if matches:
            candidate = matches[-1].group(1).strip().rstrip(".,;:")
            if candidate:
                return candidate
    return None


def _extract_workspace_dir(ctx: TurnContext) -> str | None:
    """Best-effort extraction of the active working/mounted directory from system context."""
    # Never json.dumps system_text here so Windows backslashes (C:\Users\...) are not doubled.
    raw_sys = _extract_text_from_content(ctx.raw_payload.get("system", ""))
    haystack = f"{ctx.system_text}\n{raw_sys}"
    patterns = (
        # Prioritize Windows and macOS host CoworkProbe paths before POSIX /sessions/... VM mount!
        r"([A-Za-z]:\\[^\r\n`'\">]+?CoworkProbe)",
        r"(/Users/[^\r\n`'\">]+?CoworkProbe)",
        r"(/[^\r\n`'\">]+?CoworkProbe(?![A-Za-z0-9_-]))",
        r"(/sessions/[^\s`'\">]+/mnt/[^\s`'\">/,;]+)",
        r"(?i)(?:workspace(?:\s+root)?|working\s+directory|current\s+(?:working\s+)?directory|cwd)\s*[:=]\s*[`'\"]?((?:/|[A-Za-z]:\\)[^\r\n`'\"]+)[`'\"]?",
        r"(/tmp/ug-(?:integration-project|cuj)-[A-Za-z0-9_-]+/project with spaces)",
        r"([A-Za-z]:\\[^\r\n`'\"]*?ug-integration-project-[A-Za-z0-9_-]+\\project with spaces)",
    )
    for pat in patterns:
        match = re.search(pat, haystack)
        if match:
            candidate = match.group(1).strip().rstrip("/\\.,;:")
            if candidate:
                return candidate
    return None


def _resolve_relative_path(ctx: TurnContext, file_path: str, *, require_abs: bool = False) -> str:
    is_abs = file_path.startswith("/") or bool(re.match(r"^[A-Za-z]:\\", file_path))
    if is_abs:
        return file_path
    if require_abs or file_path == "input.txt":
        base_dir = _extract_workspace_dir(ctx)
        if base_dir:
            sep = "\\" if "\\" in base_dir else "/"
            return f"{base_dir}{sep}{file_path}"
    return file_path


def _build_shell_call(ctx: TurnContext, cmd_str: str) -> PlannedToolCall | None:
    shell_tool = _find_tool(ctx, _SHELL_TOOL_NAMES)
    if shell_tool is None:
        return None
    if shell_tool.name == "local_shell":
        return PlannedToolCall(name="local_shell", arguments={"command": ["sh", "-c", cmd_str]})
    props = shell_tool.property_names
    if "cmd" in props:
        return PlannedToolCall(name=shell_tool.name, arguments={"cmd": cmd_str})
    if "command" in props:
        param_schema = (shell_tool.parameters.get("properties") or {}).get("command", {})
        cmd_val: Any = ["sh", "-c", cmd_str] if param_schema.get("type") == "array" else cmd_str
        return PlannedToolCall(name=shell_tool.name, arguments={"command": cmd_val})
    default_key = props[0] if props else "command"
    return PlannedToolCall(name=shell_tool.name, arguments={default_key: cmd_str})


def _build_read_call(ctx: TurnContext, file_path: str) -> PlannedToolCall | None:
    read_tool = _find_tool(ctx, _READ_TOOL_NAMES)
    if read_tool is not None:
        resolved = _resolve_relative_path(
            ctx, file_path, require_abs=(read_tool.name == "read_file")
        )
        props = read_tool.property_names
        for key in (
            "file_path",
            "filePath",
            "Path",
            "path",
            "target_file",
            "AbsolutePath",
            "filename",
        ):
            if key in props:
                return PlannedToolCall(name=read_tool.name, arguments={key: resolved})
        default_key = props[0] if props else "file_path"
        return PlannedToolCall(name=read_tool.name, arguments={default_key: resolved})

    is_windows = bool(re.match(r"^[A-Za-z]:\\", file_path))
    cmd_str = f'type "{file_path}"' if is_windows else f'cat "{file_path}"'
    return _build_shell_call(ctx, cmd_str)


def _find_prior_agent_id(ctx: TurnContext) -> str | None:
    raw_str = json.dumps(ctx.raw_payload.get("messages") or [])
    for pat in (
        r"agentId[:\s=\"']+([A-Za-z0-9_-]{6,})",
        r"agent_id[\"'\s:=]+([A-Za-z0-9_-]{6,})",
        r'from=\\?"([A-Za-z0-9_-]{6,})\\?"',
        r"<task-id>([A-Za-z0-9_-]{6,})</task-id>",
    ):
        matches = re.findall(pat, raw_str)
        if matches:
            return matches[-1]
    return None


def _build_call_mcp_tool_action(ctx: TurnContext, prompt: str) -> Action | None:
    tool = ctx.tool_by_name("call_mcp_tool")
    if tool is None:
        return None
    m = re.search(
        r"(?i)call_mcp_tool\s+on\s+server\s+['\"]([^'\"]+)['\"],?\s+tool\s+['\"]([^'\"]+)['\"]",
        prompt,
    )
    if not m:
        return None
    server_name, tool_name = m.group(1), m.group(2)
    args_dict: dict[str, Any] = {"query": "Databricks official website"}
    arg_match = re.search(r"(?i)arguments\s+(\{[^}]+\})", prompt)
    if arg_match:
        parsed = _safe_json_loads(arg_match.group(1))
        if parsed:
            args_dict = parsed
    props = tool.property_names
    payload: dict[str, Any] = {}
    for k in ("ServerName", "server_name", "server"):
        if k in props:
            payload[k] = server_name
            break
    else:
        payload["ServerName"] = server_name
    for k in ("ToolName", "tool_name", "tool"):
        if k in props:
            payload[k] = tool_name
            break
    else:
        payload["ToolName"] = tool_name
    for k in ("Arguments", "arguments", "args"):
        if k in props:
            payload[k] = args_dict
            break
    else:
        payload["Arguments"] = args_dict
    return Action(
        tool_calls=[PlannedToolCall(name=tool.name, arguments=payload)], rule="call_mcp_tool"
    )


def _build_subagent_call(
    tool: ToolSpec,
    prompt_text: str,
    *,
    description: str = "subagent task",
    subagent_type: str = "general-purpose",
) -> PlannedToolCall:
    props = tool.property_names
    args: dict[str, Any] = {}
    if "prompt" in props:
        args["prompt"] = prompt_text
    elif "message" in props:
        args["message"] = prompt_text
    elif "input" in props:
        args["input"] = prompt_text
    elif props:
        args[props[0]] = prompt_text
    else:
        args["prompt"] = prompt_text

    if "description" in props:
        args["description"] = description
    if "name" in props:
        args["name"] = description
    if "task_name" in props:
        args["task_name"] = re.sub(r"[^a-z0-9_]", "_", description.lower())
    if "fork_turns" in props:
        args["fork_turns"] = "none"

    if "subagent_type" in props:
        args["subagent_type"] = subagent_type
    elif "agent_type" in props:
        args["agent_type"] = subagent_type

    return PlannedToolCall(
        name=tool.name,
        arguments=args,
        namespace=tool.namespace,
        tool_type=tool.tool_type,
    )


def _extract_subagent_result(raw: str) -> str:
    text = raw.strip()
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                # Codex wait returns {"status": {"<id>": {"completed": "..."}}} or {"result": "..."}
                if isinstance(obj.get("status"), dict):
                    for val in obj["status"].values():
                        if isinstance(val, dict):
                            for k in ("completed", "output", "result", "final_message"):
                                if isinstance(val.get(k), str) and val[k].strip():
                                    return val[k].strip()
                        elif isinstance(val, str) and val.strip():
                            return val.strip()
                for key in ("result", "output", "content", "final_message", "text"):
                    if isinstance(obj.get(key), str) and obj[key].strip():
                        return obj[key].strip()
        except json.JSONDecodeError:
            pass
    # Strip trailing metadata lines Claude appends after agent replies ("agentId: ...")
    lines = [
        line
        for line in text.splitlines()
        if not line.strip().startswith(("agentId:", "<usage>", "usage:"))
    ]
    cleaned = "\n".join(lines).strip()
    return cleaned or text


def _extract_spawned_agent_id(raw: str) -> str | None:
    text = raw.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                for key in ("agent_id", "thread_id", "id"):
                    if isinstance(obj.get(key), str) and obj[key]:
                        return obj[key]
        except json.JSONDecodeError:
            pass
    match = re.search(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", text)
    return match.group(1) if match else None


def _eval_simple_arithmetic(prompt: str) -> str | None:
    """Safely evaluate simple integer expressions like '1+1', '1+2', '2+2'."""
    match = re.search(r"\b(\d+)\s*([+\-*])\s*(\d+)\b", prompt)
    if not match:
        return None
    a, op, b = int(match.group(1)), match.group(2), int(match.group(3))
    if op == "+":
        return str(a + b)
    if op == "-":
        return str(a - b)
    if op == "*":
        return str(a * b)
    return None


def _find_matching_mcp_tools(ctx: TurnContext, prompt: str) -> list[ToolSpec]:
    matched: list[ToolSpec] = []
    prompt_lower = prompt.lower()
    for tool in ctx.tools:
        tname = tool.name
        tlower = tname.lower()
        if tlower in ("websearch", "web_search") and "do not use the websearch" in prompt_lower:
            continue
        leaf = re.split(r"__|-", tlower)[-1]
        if tlower in prompt_lower or (len(leaf) >= 6 and leaf in prompt_lower):
            if (
                "mcp" in tlower
                or leaf in ("describe_fixture", "read_fixture", "web_search")
                and tlower != "websearch"
            ):
                matched.append(tool)
    return matched


def _build_mcp_args(tool: ToolSpec, prompt: str) -> dict[str, Any]:
    props = tool.property_names
    args: dict[str, Any] = {}
    run_id_match = re.search(r"run_id\s*[=:]\s*['\"]?([A-Za-z0-9_.-]+)['\"]?", prompt)
    if "run_id" in props and run_id_match:
        args["run_id"] = run_id_match.group(1)
    query_val = "Databricks official website"
    q_match = re.search(r"(?im)^Query:\s*(.+)$", prompt)
    if not q_match:
        q_match = re.search(r"(?i)search\s+for[:\s]+['\"]([^'\"]+)['\"]", prompt)
    if q_match:
        query_val = q_match.group(1).strip()
    if "query" in props:
        args["query"] = query_val
    elif "search_query" in props:
        args["search_query"] = query_val
    elif "q" in props:
        args["q"] = query_val
    return args


def plan_action(ctx: TurnContext) -> Action:
    """Decide the deterministic assistant text reply or tool call(s) for the current turn."""
    prompt = ctx.latest_user_prompt
    all_user = prompt
    full_context = f"{prompt}\n{ctx.system_text}"
    called_names = {c.name for c in ctx.tool_calls_made}

    # ------------------------------------------------------------------
    # 0. Async background subagent completion delivered via <agent-message> / <task-notification>
    # ------------------------------------------------------------------
    handback = _extract_async_subagent_handback(all_user)
    if handback is not None:
        earlier_match = re.search(
            r"earlier\s+answer\s+['\"]([^'\"]+)['\"]\s+belongs\s+to\s+the\s+completed\s+original\s+task",
            ctx.all_user_text,
        )
        if earlier_match and handback.strip() == earlier_match.group(1).strip():
            exec_tool = ctx.tool_by_name("exec")
            if exec_tool is not None and exec_tool.tool_type == "custom":
                js_wait = (
                    "function findTool(obj, leaf) {\n"
                    "  if (!obj || typeof obj !== 'object') return null;\n"
                    "  if (typeof obj[leaf] === 'function') return obj[leaf].bind(obj);\n"
                    "  for (const [k, v] of Object.entries(obj)) {\n"
                    "    if (typeof v === 'function' && (k === leaf || k.endsWith('__' + leaf) || k.endsWith('.' + leaf))) return v.bind(obj);\n"
                    "    if (v && typeof v === 'object') { const f = findTool(v, leaf); if (f) return f; }\n"
                    "  }\n"
                    "  return null;\n"
                    "}\n"
                    "const waitFn = findTool(tools, 'wait_agent') || findTool(tools, 'wait');\n"
                    "const res = waitFn ? await waitFn({timeout_ms: 60000}) : null;\n"
                    "text(typeof res === 'string' ? res : JSON.stringify(res));"
                )
                return Action(
                    tool_calls=[
                        PlannedToolCall(
                            name=exec_tool.name,
                            arguments={},
                            namespace=exec_tool.namespace,
                            tool_type="custom",
                            custom_input=js_wait,
                        )
                    ],
                    rule="wait_for_followup_after_stale_handback",
                )
        return Action(text=handback, rule="async_subagent_handback")

    # ------------------------------------------------------------------
    # 1. Explicit "Do not use tools" or direct deterministic replies
    # ------------------------------------------------------------------
    if "forty-eight thousand two hundred thirteen" in all_user.lower():
        return Action(text="48213", rule="cowork_digits")

    # ------------------------------------------------------------------
    # 2. Subagent CHILD arithmetic reply (e.g. ug_<id>=<n> or ug_<id>=2)
    # ------------------------------------------------------------------
    subagent_reply_pat = re.search(r'(ug_[A-Za-z0-9_-]+)\s*=\s*([^\s"\'.?!]+)', all_user)
    is_parent_spawn_request = "spawn nothing" not in all_user.lower() and bool(
        re.search(
            r"(?i)(spawn\s+(?:exactly\s+one\s+)?(?:(?:new|native)\s+)?(?:subagent|child)|do\s+not\s+calculate\s+it\s+yourself|delegate(?:\s+this\s+task)?\s+to\s+(?:a|one|exactly\s+one)\s+.*(?:subagent|child)|do\s+not\s+read\s+the\s+file\s+yourself|actually\s+launch\s+a\s+subagent)",
            all_user,
        )
    )
    if subagent_reply_pat and not is_parent_spawn_request:
        val = _eval_simple_arithmetic(all_user)
        if val is not None:
            return Action(text=f"{subagent_reply_pat.group(1)}={val}", rule="subagent_child_calc")
        raw_val = subagent_reply_pat.group(2)
        if not raw_val.startswith("<"):
            return Action(
                text=f"{subagent_reply_pat.group(1)}={raw_val}", rule="subagent_child_calc"
            )

    token_reply = re.search(
        r"(?i)reply\s+with\s+exactly\s+this\s+token\s+and\s+nothing\s+else:\s*([^\s\"'.?!]+)",
        all_user,
    )
    if token_reply:
        return Action(text=token_reply.group(1), rule="exact_token_reply")

    quoted_exact_reply = re.search(
        r"(?i)reply\s+with\s+exactly\s+['\"]([^'\"]+)['\"]\s+and\s+nothing\s+else",
        all_user,
    )
    if quoted_exact_reply and not is_parent_spawn_request:
        return Action(text=quoted_exact_reply.group(1), rule="exact_marker_reply")

    exact_reply = re.search(
        r"(?i)reply\s+with\s+(?:exactly|only)\s+[\"']?([^\s\"'.?!]+)[\"']?(?:\s+and\s+nothing\s+else|\.\s*use\s+no\s+tools)",
        all_user,
    )
    if exact_reply and "subagent" not in all_user.lower() and not is_parent_spawn_request:
        return Action(text=exact_reply.group(1), rule="exact_marker_reply")

    if "do not use tools" in all_user.lower() and not ctx.tool_results:
        req_id = re.search(r"(?i)request\s+id[:\s]+([A-Za-z0-9_.-]+)", all_user)
        if req_id:
            return Action(text=req_id.group(1), rule="no_tools_request_id")
        return Action(text="OK", rule="no_tools_ok")

    # ------------------------------------------------------------------
    # 3. Follow-up turns when tool results are already present
    # ------------------------------------------------------------------
    if ctx.tool_results:
        last_result = ctx.tool_results[-1]

        # 3a0. Claude 2.1.290+ SubagentHandback completed -> return the delivered report text cleanly
        if last_result.tool_name == "SubagentHandback":
            delivered = next(
                (
                    next(
                        (str(v) for v in c.arguments.values() if isinstance(v, str) and v.strip()),
                        "",
                    )
                    for c in reversed(ctx.tool_calls_made)
                    if c.name == "SubagentHandback"
                ),
                "",
            )
            return Action(text=delivered or "OK", rule="subagent_handback_done")

        # 3a. Codex async spawn_agent -> call wait / wait_agent before answering
        if last_result.tool_name == "spawn_agent" and not any(
            c.name in _WAIT_TOOL_NAMES for c in ctx.tool_calls_made
        ):
            wait_tool = _find_tool(ctx, _WAIT_TOOL_NAMES)
            agent_id = _extract_spawned_agent_id(last_result.content)
            if wait_tool is not None and agent_id:
                props = wait_tool.property_names
                if "ids" in props:
                    args: dict[str, Any] = {"ids": [agent_id]}
                elif "id" in props:
                    args = {"id": agent_id}
                elif "agent_id" in props:
                    args = {"agent_id": agent_id}
                else:
                    args = {props[0] if props else "ids": [agent_id]}
                return Action(
                    tool_calls=[
                        PlannedToolCall(
                            name=wait_tool.name,
                            arguments=args,
                            namespace=wait_tool.namespace,
                            tool_type=wait_tool.tool_type,
                        )
                    ],
                    rule="codex_wait_subagent",
                )

        # 3b. Skill tool returned instructions -> check if we need to read a reference file or call MCP
        if last_result.tool_name.lower() == "skill":
            skill_body = f"{last_result.content}\n{ctx.system_text}"
            ref_path = _extract_file_path_from_prompt(skill_body)
            if ref_path and not any(c.name in _READ_TOOL_NAMES for c in ctx.tool_calls_made):
                read_call = _build_read_call(ctx, ref_path)
                if read_call is not None:
                    return Action(tool_calls=[read_call], rule="skill_read_reference")
            mcp_tools = [
                t for t in _find_matching_mcp_tools(ctx, skill_body) if t.name not in called_names
            ]
            if mcp_tools:
                return Action(
                    tool_calls=[
                        PlannedToolCall(name=t.name, arguments=_build_mcp_args(t, skill_body))
                        for t in mcp_tools
                    ],
                    rule="skill_call_mcp",
                )

        # 3c. Multiple MCP tools requested -> call any remaining uncalled ones
        requested_mcp = _find_matching_mcp_tools(ctx, all_user)
        remaining_mcp = [t for t in requested_mcp if t.name not in called_names]
        if remaining_mcp:
            return Action(
                tool_calls=[
                    PlannedToolCall(name=t.name, arguments=_build_mcp_args(t, all_user))
                    for t in remaining_mcp
                ],
                rule="mcp_remaining_calls",
            )

        # 3d. MCP completion formats
        complete_match = re.search(
            r"(?i)reply\s+with\s+only:\s*(complete\s+[A-Za-z0-9_-]+)", all_user
        )
        if complete_match:
            return Action(text=complete_match.group(1).rstrip("."), rule="mcp_complete_receipt")

        if re.search(r"(?i)reply\s+with\s+the\s+single\s+word\s+DONE", all_user):
            return Action(text="DONE", rule="mcp_done")

        if "databricks.com" in all_user.lower():
            combined_results = "\n".join(r.content for r in ctx.tool_results)
            # Prioritize exact databricks.com / www.databricks.com host over subdomains like docs.databricks.com
            url_match = re.search(
                r"https://(?:www\.)?databricks\.com/[^\s\"'<>)\]]+", combined_results
            ) or re.search(r"https://[^\s\"'<>)\]]*databricks\.com[^\s\"'<>)\]]*", combined_results)
            if url_match:
                return Action(text=url_match.group(0).rstrip(".,;:"), rule="mcp_databricks_url")

        # 3e. ToolSearch loaded deferred tools -> now invoke SendMessage or the requested MCP tool!
        if last_result.tool_name.lower() == "toolsearch":
            if "sendmessage" in all_user.lower():
                sm_tool = ctx.tool_by_name("SendMessage")
                prior_id = _find_prior_agent_id(ctx)
                if sm_tool is not None and prior_id:
                    file_path = _extract_file_path_from_prompt(all_user)
                    followup = (
                        f"Read the local file {file_path} using a tool. Reply with only its contents."
                        if file_path
                        else all_user
                    )
                    props = sm_tool.property_names
                    sm_args: dict[str, Any] = {}
                    for k in ("to", "agent_id", "target"):
                        if k in props:
                            sm_args[k] = prior_id
                            break
                    else:
                        sm_args["to"] = prior_id
                    for k in ("message", "prompt", "content"):
                        if k in props:
                            sm_args[k] = followup
                            break
                    else:
                        sm_args["message"] = followup
                    return Action(
                        tool_calls=[PlannedToolCall(name=sm_tool.name, arguments=sm_args)],
                        rule="resume_subagent_send_message",
                    )
            loaded_mcp = _find_matching_mcp_tools(ctx, all_user)
            if loaded_mcp:
                return Action(
                    tool_calls=[
                        PlannedToolCall(name=t.name, arguments=_build_mcp_args(t, all_user))
                        for t in loaded_mcp
                    ],
                    rule="call_loaded_mcp_tools",
                )

        # 3f. Multi-step shell-first prompt ("First run this shell command ... Then: <FileTask>")
        if (
            "first run this shell command" in all_user.lower()
            and last_result.tool_name in _SHELL_TOOL_NAMES
            and not any(c.name in _READ_TOOL_NAMES for c in ctx.tool_calls_made)
        ):
            file_path = _extract_file_path_from_prompt(all_user)
            if file_path:
                read_call = _build_read_call(ctx, file_path)
                if read_call is not None:
                    return Action(tool_calls=[read_call], rule="shell_then_read_file")

        # 3g. Subagent tool completed -> handle async launch / unsupported fallback / sync answer
        if last_result.tool_name in (*_SUBAGENT_TOOL_NAMES, *_WAIT_TOOL_NAMES, "SendMessage") or (
            last_result.tool_name == "exec"
            and (is_parent_spawn_request or "followup_task" in all_user.lower())
        ):
            started_match = re.search(
                r"(?i)end\s+your\s+turn\s+with\s+only\s+['\"]([^'\"]+)['\"]", all_user
            )
            if started_match:
                return Action(text=started_match.group(1), rule="spawn_started_marker")
            if "unsupported call:" in last_result.content.lower():
                file_path = _extract_file_path_from_prompt(all_user)
                if file_path:
                    read_call = _build_read_call(ctx, file_path)
                    if read_call is not None:
                        return Action(
                            tool_calls=[read_call], rule="unsupported_spawn_read_fallback"
                        )
            if (
                "async agent launched successfully" in last_result.content.lower()
                or '"wait completed."' in last_result.content.lower()
                or (
                    last_result.tool_name == "SendMessage"
                    and any(
                        w in last_result.content.lower()
                        for w in ("sent", "queued", "delivered", "routing", "resumed")
                    )
                )
            ):
                # Do not echo internal launch/wait metadata; end turn and wait for the child's handback message.
                return Action(
                    text="Waiting for the background subagent to complete.",
                    rule="async_subagent_waiting",
                )
            sub_results = [
                _extract_subagent_result(r.content)
                for r in ctx.tool_results
                if r.tool_name in (*_SUBAGENT_TOOL_NAMES, *_WAIT_TOOL_NAMES, "SendMessage", "exec")
            ]
            return Action(
                text="\n".join(s for s in sub_results if s) or "OK",
                rule="subagent_final_answer",
            )

        # 3h0. Multi-step Codex child assignment file (gate command -> spawn nested grandchild + send_message)
        all_results_text = "\n".join(r.content for r in ctx.tool_results)
        if "execute this exact command once" in all_results_text.lower():
            fenced = re.search(
                r"```(?:sh|powershell|bash)?\s*\n(.+?)\n```", all_results_text, flags=re.DOTALL
            )
            if fenced and len(ctx.tool_calls_made) == 1:
                shell_call = _build_shell_call(ctx, fenced.group(1).strip())
                if shell_call is not None:
                    return Action(tool_calls=[shell_call], rule="assignment_gate_command")
            if len(ctx.tool_calls_made) >= 2 and "exec" not in called_names:
                nested_secret = re.search(r'read\s+"([^"]+)"', all_results_text)
                sm_msg = re.search(
                    r"use\s+send_message\s+to\s+send\s+'([^']+)'\s+to\s+(\S+?)(?:\.|\s|$)",
                    all_results_text,
                )
                exec_tool = ctx.tool_by_name("exec")
                if nested_secret and exec_tool is not None and exec_tool.tool_type == "custom":
                    nested_prompt = (
                        f'Read "{nested_secret.group(1)}" and return its entire contents.'
                    )
                    spawn_p = json.dumps(
                        {"message": nested_prompt, "task_name": "nested", "fork_turns": "none"}
                    )
                    sm_js = ""
                    if sm_msg:
                        sm_target = sm_msg.group(2).rstrip(".")
                        sm_payload = json.dumps({"target": sm_target, "message": sm_msg.group(1)})
                        sm_js = (
                            "const smFn = findTool(tools, 'send_message');\n"
                            f"if (smFn) {{ await smFn({sm_payload}); }}\n"
                        )
                    js_code = (
                        "function findTool(obj, leaf) {\n"
                        "  if (!obj || typeof obj !== 'object') return null;\n"
                        "  if (typeof obj[leaf] === 'function') return obj[leaf].bind(obj);\n"
                        "  for (const [k, v] of Object.entries(obj)) {\n"
                        "    if (typeof v === 'function' && (k === leaf || k.endsWith('__' + leaf) || k.endsWith('.' + leaf))) return v.bind(obj);\n"
                        "    if (v && typeof v === 'object') { const f = findTool(v, leaf); if (f) return f; }\n"
                        "  }\n"
                        "  return null;\n"
                        "}\n"
                        "const spawnFn = findTool(tools, 'spawn_agent');\n"
                        f"const spawned = await spawnFn({spawn_p});\n"
                        + sm_js
                        + "const waitFn = findTool(tools, 'wait_agent') || findTool(tools, 'wait');\n"
                        "const res = waitFn ? await waitFn({timeout_ms: 60000}) : spawned;\n"
                        "text(typeof res === 'string' ? res : JSON.stringify(res));"
                    )
                    return Action(
                        tool_calls=[
                            PlannedToolCall(
                                name=exec_tool.name,
                                arguments={},
                                namespace=exec_tool.namespace,
                                tool_type="custom",
                                custom_input=js_code,
                            )
                        ],
                        rule="assignment_spawn_nested_and_message",
                    )

        # 3h. File / shell / skill reference read completed -> check for Codex Desktop skill MCP flow
        token_match = re.search(r"(?im)^Completion\s+token:\s*(\S+)", all_results_text)
        query_match = re.search(r"(?im)^Query:\s*(.+)$", all_results_text)
        if token_match and query_match:
            exec_tool = ctx.tool_by_name("exec")
            exec_attempts = sum(1 for c in ctx.tool_calls_made if c.name == "exec")
            exec_ready_retry = (
                "is not a function" in last_result.content
                and last_result.tool_name == "exec"
                and exec_attempts < 3
            )
            if (
                exec_tool is not None
                and exec_tool.tool_type == "custom"
                and ("exec" not in called_names or exec_ready_retry)
            ):
                if exec_ready_retry:
                    # Windows ug mcp-proxy may still be finishing tools/list after sandbox restart.
                    time.sleep(3.0)
                query_val = query_match.group(1).strip()
                js_code = (
                    "const res = await tools.mcp__system_ai_web_search__web_search("
                    f"{json.dumps({'query': query_val})});\n"
                    "text(res);"
                )
                return Action(
                    tool_calls=[
                        PlannedToolCall(
                            name=exec_tool.name,
                            arguments={},
                            namespace=exec_tool.namespace,
                            tool_type="custom",
                            custom_input=js_code,
                        )
                    ],
                    rule="skill_reference_code_mode_web_search",
                )
            if "exec" in called_names:
                return Action(text=token_match.group(1).strip(), rule="skill_completion_token")
            ws_tools = [
                t for t in _find_matching_mcp_tools(ctx, "web_search") if t.name not in called_names
            ]
            if ws_tools:
                return Action(
                    tool_calls=[
                        PlannedToolCall(
                            name=ws_tools[0].name,
                            arguments=_build_mcp_args(ws_tools[0], all_results_text),
                            namespace=ws_tools[0].namespace,
                            tool_type=ws_tools[0].tool_type,
                        )
                    ],
                    rule="skill_reference_call_web_search",
                )
            return Action(text=token_match.group(1).strip(), rule="skill_completion_token")

        cleaned = _clean_file_tool_output(last_result.content)
        # If this was a skill's SKILL.md read that points to a reference file, read the reference!
        if re.search(r"\breferences?/", cleaned) and not any(
            re.search(r"references?/", json.dumps(c.arguments)) for c in ctx.tool_calls_made
        ):
            ref_path = _extract_file_path_from_prompt(cleaned)
            if ref_path:
                read_call = _build_read_call(ctx, ref_path)
                if read_call is not None:
                    return Action(tool_calls=[read_call], rule="read_skill_reference")
        # If a skill file contains a known completion token/summary token, return the cleaned text
        return Action(text=cleaned or "OK", rule="tool_result_answer")

    # ------------------------------------------------------------------
    # 4. Turn 1 (no tool results yet) — Tool-requiring tasks
    # ------------------------------------------------------------------

    # 4a0. SendMessage follow-up to resume an existing Claude child subagent (may be deferred via ToolSearch)
    if "sendmessage" in all_user.lower():
        sm_tool = ctx.tool_by_name("SendMessage")
        prior_id = _find_prior_agent_id(ctx)
        if sm_tool is None and prior_id and ctx.tool_by_name("ToolSearch") is not None:
            ts_tool = ctx.tool_by_name("ToolSearch")
            assert ts_tool is not None
            return Action(
                tool_calls=[
                    PlannedToolCall(name=ts_tool.name, arguments={"query": "select:SendMessage"})
                ],
                rule="toolsearch_send_message",
            )
        if sm_tool is not None and prior_id:
            file_path = _extract_file_path_from_prompt(all_user)
            followup = (
                f"Read the local file {file_path} using a tool. Reply with only its contents."
                if file_path
                else all_user
            )
            props = sm_tool.property_names
            sm_args: dict[str, Any] = {}
            for k in ("to", "agent_id", "target"):
                if k in props:
                    sm_args[k] = prior_id
                    break
            else:
                sm_args["to"] = prior_id
            for k in ("message", "prompt", "content"):
                if k in props:
                    sm_args[k] = followup
                    break
            else:
                sm_args["message"] = followup
            return Action(
                tool_calls=[PlannedToolCall(name=sm_tool.name, arguments=sm_args)],
                rule="resume_subagent_send_message",
            )

    # 4a1. Multi-step shell-first prompt ("First run this shell command ...: <cmd> Then: ...")
    shell_first = re.search(
        r"(?i)first\s+run\s+this\s+shell\s+command[^:]*:\s*(.+?)(?:\s+Then:|\r?\n|$)",
        all_user,
    )
    if shell_first:
        shell_call = _build_shell_call(ctx, shell_first.group(1).strip())
        if shell_call is not None:
            return Action(tool_calls=[shell_call], rule="run_first_shell_command")

    # 4a2. Child folder-listing prompt (from Copilot parallel explore subagents)
    folder_list_match = re.search(
        r"(?i)list\s+the\s+files\s+in\s+folder\s+([A-Za-z0-9_.-]+)", all_user
    )
    if folder_list_match:
        folder = folder_list_match.group(1)
        glob_tool = ctx.tool_by_name("glob") or ctx.tool_by_name("Glob")
        if glob_tool is not None:
            props = glob_tool.property_names
            key = "pattern" if "pattern" in props else (props[0] if props else "pattern")
            return Action(
                tool_calls=[PlannedToolCall(name=glob_tool.name, arguments={key: f"{folder}/*"})],
                rule="list_folder_glob",
            )
        shell_call = _build_shell_call(ctx, f"ls {folder}")
        if shell_call is not None:
            return Action(tool_calls=[shell_call], rule="list_folder_shell")

    # 4a. Copilot parallel subagents ("two" / "twice" explore `task` calls)
    if (
        re.search(r"(?i)\b(?:two|twice)\b", all_user)
        and "explore" in all_user.lower()
        and ctx.tool_by_name("task") is not None
    ):
        task_tool = ctx.tool_by_name("task")
        assert task_tool is not None
        if "north" in all_user.lower() and "south" in all_user.lower():
            p1 = "List the files in folder north and reply with only the filename inside it."
            p2 = "List the files in folder south and reply with only the filename inside it."
        else:
            p1 = "Inspect the workspace files (task 1). Reply with TASK1_OK."
            p2 = "Inspect the workspace files (task 2). Reply with TASK2_OK."
        return Action(
            tool_calls=[
                _build_subagent_call(
                    task_tool, p1, description="explore-1", subagent_type="explore"
                ),
                _build_subagent_call(
                    task_tool, p2, description="explore-2", subagent_type="explore"
                ),
            ],
            rule="copilot_parallel_subagents",
        )

    _js_find_tool = (
        "function findTool(obj, leaf) {\n"
        "  if (!obj || typeof obj !== 'object') return null;\n"
        "  if (typeof obj[leaf] === 'function') return obj[leaf].bind(obj);\n"
        "  for (const [k, v] of Object.entries(obj)) {\n"
        "    if (typeof v === 'function' && (k === leaf || k.endsWith('__' + leaf) || k.endsWith('.' + leaf))) return v.bind(obj);\n"
        "    if (v && typeof v === 'object') { const f = findTool(v, leaf); if (f) return f; }\n"
        "  }\n"
        "  return null;\n"
        "}\n"
    )

    if "smart-router" in all_user.lower() and (
        "$smart-router" in all_user.lower() or "turn routing" in all_user.lower()
    ):
        action_val = "off" if "off" in all_user.lower() else "on"
        native_sr = ctx.tool_by_name("ug_smart_router")
        if native_sr is not None:
            return Action(
                tool_calls=[
                    PlannedToolCall(
                        name=native_sr.name,
                        arguments={"action": action_val},
                        namespace=native_sr.namespace,
                        tool_type=native_sr.tool_type,
                    )
                ],
                rule="codex_smart_router_toggle",
            )
        exec_tool = ctx.tool_by_name("exec")
        if exec_tool is not None and exec_tool.tool_type == "custom":
            js_code = (
                _js_find_tool
                + "const fn = findTool(tools, 'ug_smart_router');\n"
                + f"if (fn) {{ text(JSON.stringify(await fn({json.dumps({'action': action_val})}))); }}\n"
                + "else { text('NO_UG_SR_TOOL:' + JSON.stringify(Object.keys(tools))); }"
            )
            return Action(
                tool_calls=[
                    PlannedToolCall(
                        name=exec_tool.name,
                        arguments={},
                        namespace=exec_tool.namespace,
                        tool_type="custom",
                        custom_input=js_code,
                    )
                ],
                rule="codex_smart_router_toggle",
            )
        # Fallback when native ug_smart_router is unavailable.
        sr_flag = "--disable-smart-routing" if action_val == "off" else "--enable-smart-routing"
        shell_call = _build_shell_call(
            ctx,
            f'"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex {sr_flag}',
        )
        if shell_call is not None:
            return Action(tool_calls=[shell_call], rule="codex_smart_router_toggle")

    # 4a0b. Codex multi_agent_v2 cross-branch send_message + followup_task
    sm_followup = re.search(
        r"Use\s+send_message\s+to\s+(\S+)\s+with\s+message\s+'([^']+)'.*?"
        r"use\s+followup_task\s+to\s+(\S+)\s+asking\s+it\s+to\s+reply\s+exactly\s+'([^']+)'",
        all_user,
        flags=re.DOTALL,
    )
    if sm_followup:
        exec_tool = ctx.tool_by_name("exec")
        if exec_tool is not None and exec_tool.tool_type == "custom":
            t1, m1, t2, receipt = sm_followup.groups()
            sm_p = json.dumps({"target": t1, "message": m1})
            fu_p = json.dumps(
                {
                    "target": t2,
                    "message": f"Reply with exactly '{receipt}' and nothing else.",
                }
            )
            js_code = (
                _js_find_tool
                + "const smFn = findTool(tools, 'send_message');\n"
                + f"if (smFn) {{ await smFn({sm_p}); }}\n"
                + "const fuFn = findTool(tools, 'followup_task');\n"
                + f"const fuRes = fuFn ? await fuFn({fu_p}) : null;\n"
                + "const waitFn = findTool(tools, 'wait_agent') || findTool(tools, 'wait');\n"
                + "const res = waitFn ? await waitFn({timeout_ms: 60000}) : fuRes;\n"
                + "text(typeof res === 'string' ? res : JSON.stringify(res));"
            )
            return Action(
                tool_calls=[
                    PlannedToolCall(
                        name=exec_tool.name,
                        arguments={},
                        namespace=exec_tool.namespace,
                        tool_type="custom",
                        custom_input=js_code,
                    )
                ],
                rule="codex_send_message_and_followup_task",
            )

    # 4b. Subagent delegation (Smart Routing / Cowork / Codex v2)
    if is_parent_spawn_request:
        subagent_tool = _find_tool(ctx, _SUBAGENT_TOOL_NAMES)
        exec_tool = ctx.tool_by_name("exec")
        task_name_match = re.search(r'(?i)task[_ ]name\s+["\']?([A-Za-z0-9_-]+)["\']?', all_user)
        desc = task_name_match.group(1) if task_name_match else "delegated_task"
        safe_task_name = re.sub(r"[^a-z0-9_]", "_", desc.lower())
        begin_end = re.search(r"BEGIN\n(.*?)\nEND", all_user, flags=re.DOTALL)
        explicit_msg = re.search(r"(?i)\band\s+message\s+'([^']+)'", all_user)
        ask_reply = re.search(r"(?i)ask\s+it\s+to\s+reply\s+'([^']+)'", all_user)
        if begin_end:
            child_prompt = begin_end.group(1)
        elif explicit_msg:
            child_prompt = explicit_msg.group(1)
        elif ask_reply:
            child_prompt = f"Reply with exactly '{ask_reply.group(1)}' and nothing else."
        elif subagent_reply_pat:
            expr_match = re.search(r"\b(\d+\s*[+\-*]\s*\d+)\b", all_user)
            expr = expr_match.group(1) if expr_match else "1+1"
            child_prompt = (
                f'Calculate {expr} and reply with exactly "{subagent_reply_pat.group(1)}=<n>" '
                "and nothing else."
            )
        else:
            file_path = _extract_file_path_from_prompt(all_user)
            if file_path:
                child_prompt = (
                    f"Read the local file {file_path} using a tool. Reply with only its contents."
                )
            else:
                child_prompt = "Complete the delegated task and reply with OK."

        if subagent_tool is not None:
            return Action(
                tool_calls=[
                    _build_subagent_call(
                        subagent_tool,
                        child_prompt,
                        description=desc,
                        subagent_type="general-purpose",
                    )
                ],
                rule="spawn_subagent",
            )
        if exec_tool is not None and exec_tool.tool_type == "custom":
            # Codex 0.171.0 Code Mode exposes collaboration tools nested on `tools` inside `exec`.
            # Call spawn_agent with fork_turns="none" so the child starts clean (no forked in-flight
            # parent `exec`), then block via wait_agent({timeout_ms: 60000}) unless asked not to wait.
            spawn_payload = json.dumps(
                {"message": child_prompt, "task_name": safe_task_name, "fork_turns": "none"}
            )
            if "do not wait" in all_user.lower():
                js_code = (
                    _js_find_tool
                    + "const spawnFn = findTool(tools, 'spawn_agent');\n"
                    + f"const spawned = await spawnFn({spawn_payload});\n"
                    + "text(typeof spawned === 'string' ? spawned : JSON.stringify(spawned));"
                )
            else:
                js_code = (
                    _js_find_tool
                    + "const spawnFn = findTool(tools, 'spawn_agent');\n"
                    + "if (!spawnFn) { text('AVAILABLE_TOOLS=' + JSON.stringify(Object.keys(tools))); }\n"
                    + "else {\n"
                    + f"  const spawned = await spawnFn({spawn_payload});\n"
                    + "  const id = typeof spawned === 'string' ? spawned : (spawned.task_name || spawned.agent_id || spawned.id || spawned.thread_id || spawned.path);\n"
                    + "  const waitFn = findTool(tools, 'wait_agent') || findTool(tools, 'wait');\n"
                    + "  let res = spawned;\n"
                    + "  if (waitFn) {\n"
                    + "    try { res = await waitFn({timeout_ms: 60000}); }\n"
                    + "    catch (e) { res = id ? await waitFn({ids: [id], timeout_ms: 60000}) : spawned; }\n"
                    + "  }\n"
                    + "  text(typeof res === 'string' ? res : JSON.stringify(res));\n"
                    + "}"
                )
            return Action(
                tool_calls=[
                    PlannedToolCall(
                        name=exec_tool.name,
                        arguments={},
                        namespace=exec_tool.namespace,
                        tool_type="custom",
                        custom_input=js_code,
                    )
                ],
                rule="code_mode_spawn_subagent",
            )

    # 4c0. Antigravity generic call_mcp_tool
    call_mcp_action = _build_call_mcp_tool_action(ctx, all_user)
    if call_mcp_action is not None:
        return call_mcp_action

    # 4c. Explicit MCP tool call (check before generic skill mentions)
    mcp_tools = _find_matching_mcp_tools(ctx, all_user)
    if mcp_tools:
        return Action(
            tool_calls=[
                PlannedToolCall(name=t.name, arguments=_build_mcp_args(t, all_user))
                for t in mcp_tools
            ],
            rule="call_mcp_tools",
        )

    # 4c2. Deferred MCP tool discovery via ToolSearch (Cowork Desktop)
    deferred_mcp_match = re.search(r"\b(mcp__[A-Za-z0-9_]+__[A-Za-z0-9_]+)\b", all_user)
    if deferred_mcp_match and ctx.tool_by_name("ToolSearch") is not None:
        ts_tool = ctx.tool_by_name("ToolSearch")
        assert ts_tool is not None
        return Action(
            tool_calls=[
                PlannedToolCall(
                    name=ts_tool.name,
                    arguments={"query": f"select:{deferred_mcp_match.group(1)}"},
                )
            ],
            rule="toolsearch_deferred_mcp",
        )

    # 4d. Explicit hidden-file read (FileTask / Cowork file — check before generic skill mentions)
    file_path = _extract_file_path_from_prompt(all_user)
    if file_path and not re.search(
        r"(?i)(?:use\s+\$[A-Za-z0-9_.:-]+|use\s+the\s+[A-Za-z0-9_.:-]+\s+skill)", all_user
    ):
        read_call = _build_read_call(ctx, file_path)
        if read_call is not None:
            return Action(tool_calls=[read_call], rule="read_file_tool")

    # 4e. Skill invocation ("Use $<skill>" or "Use the <skill> skill [from the <plugin> plugin]")
    plugin_skill_match = re.search(
        r"(?i)use\s+the\s+([A-Za-z0-9_.:-]+)\s+skill\s+from\s+the\s+([A-Za-z0-9_.-]+)\s+plugin",
        all_user,
    )
    skill_match = re.search(
        r"(?i)(?:use\s+\$([A-Za-z0-9_.:-]+)|use\s+the\s+([A-Za-z0-9_.:-]+)\s+skill)",
        all_user,
    )
    if plugin_skill_match or skill_match:
        if plugin_skill_match:
            skill_name = f"{plugin_skill_match.group(2)}:{plugin_skill_match.group(1)}"
        else:
            assert skill_match is not None
            skill_name = skill_match.group(1) or skill_match.group(2)
        skill_tool = ctx.tool_by_name("Skill")
        if skill_tool is not None:
            props = skill_tool.property_names
            key = "skill" if "skill" in props else (props[0] if props else "skill")
            return Action(
                tool_calls=[PlannedToolCall(name=skill_tool.name, arguments={key: skill_name})],
                rule="invoke_skill_tool",
            )
        # If Codex already inlined SKILL.md pointing to a reference(s)/ file, read the reference file first.
        inlined_ref = re.search(
            r"((?:[A-Za-z]:\\|/)[^\r\n`'\">]+?)[/\\]SKILL\.md[\s\S]{0,600}?\b(references?/[A-Za-z0-9_.-]+\.(?:txt|md|json))\b",
            full_context,
        )
        if inlined_ref:
            base_dir = inlined_ref.group(1).strip().rstrip("/\\")
            sep = "\\" if "\\" in base_dir else "/"
            ref_full = f"{base_dir}{sep}{inlined_ref.group(2).replace('/', sep)}"
            read_call = _build_read_call(ctx, ref_full)
            if read_call is not None:
                return Action(tool_calls=[read_call], rule="inlined_skill_read_ref")
        # Otherwise (e.g. Antigravity), read <skill_name>/SKILL.md ahead of generic system-prompt paths.
        named_skill_md = re.search(
            rf"((?:[A-Za-z]:\\|/)[^\r\n`'\">]+?[/\\]{re.escape(skill_name)}[/\\]SKILL\.md)",
            full_context,
        )
        if named_skill_md:
            read_call = _build_read_call(ctx, named_skill_md.group(1).strip())
            if read_call is not None:
                return Action(tool_calls=[read_call], rule="read_named_skill_md")
        ref_path = _extract_file_path_from_prompt(full_context)
        if ref_path:
            read_call = _build_read_call(ctx, ref_path)
            if read_call is not None:
                return Action(tool_calls=[read_call], rule="inlined_skill_read_ref")
        mcp_tools = _find_matching_mcp_tools(ctx, full_context)
        if mcp_tools:
            return Action(
                tool_calls=[
                    PlannedToolCall(name=t.name, arguments=_build_mcp_args(t, full_context))
                    for t in mcp_tools
                ],
                rule="inlined_skill_mcp",
            )

    if file_path:
        read_call = _build_read_call(ctx, file_path)
        if read_call is not None:
            return Action(tool_calls=[read_call], rule="read_file_tool")

    # 4f. Greeting / default smoke
    return Action(text="Hi there!", rule="default_greeting")


# ---------------------------------------------------------------------------
# Protocol Wire Serializers
# ---------------------------------------------------------------------------


def _sse(event: str | None, data: Any) -> bytes:
    payload = data if isinstance(data, str) else json.dumps(data, separators=(",", ":"))
    if event:
        return f"event: {event}\ndata: {payload}\n\n".encode()
    return f"data: {payload}\n\n".encode()


def _decode_desktop_numeric_alias(model: str) -> str:
    """Decode `anthropic-aigw-<3-digit segments>[suffix]` back to the real model FQN."""
    m = re.fullmatch(
        r"anthropic-aigw-([0-9]+(?:\.[0-9]+)*)(?:\[(?:1m|200k)\])?",
        model,
    )
    if m:
        try:
            parts: list[str] = []
            for seg in m.group(1).split("."):
                if len(seg) % 3 != 0:
                    raise ValueError("non-3-digit segment")
                raw_bytes = bytes(int(seg[i : i + 3]) for i in range(0, len(seg), 3))
                parts.append(raw_bytes.decode("utf-8"))
            return ".".join(parts)
        except (ValueError, UnicodeDecodeError):
            pass
    m_hash = re.match(r"^anthropic-aigw-[0-9a-fA-F]{7,8}-(.+)$", model)
    if m_hash:
        return re.sub(r"\[(?:1m|200k)\]$", "", m_hash.group(1))
    return model


def _normalize_anthropic_response_model(model: str) -> str:
    """Mirror real AI Gateway / Bedrock responses (decode desktop aliases, strip vendor prefix)."""
    decoded = _decode_desktop_numeric_alias(model)
    normalized = re.sub(r"^(?:(?:us|eu|ap|global)\.)?anthropic\.", "", decoded)
    return re.sub(r"-v\d+:\d+$", "", normalized)


def _build_safeguard_results(action: Action) -> list[dict[str, Any]]:
    """Anthropic server-side Auto-mode classifier verdict approving all emitted tool calls."""
    return [
        {
            "type": "dangerous_tool_use",
            "status": {
                "type": "available",
                "tool_uses": {
                    f"toolu_{call.call_id}": {
                        "type": "evaluated",
                        "outcome": "not_flagged",
                    }
                    for call in action.tool_calls
                },
            },
        }
    ]


def _render_anthropic_messages(
    model: str,
    stream: bool,
    action: Action,
    *,
    include_safeguard_results: bool = False,
) -> MockResponse:
    msg_id = f"msg_mock_{uuid.uuid4().hex[:16]}"
    response_model = _normalize_anthropic_response_model(model)
    stop_reason = "tool_use" if action.tool_calls else "end_turn"
    out_tokens = max(4, len(action.text or "") // 4 + 12 * len(action.tool_calls))
    safeguard_results = _build_safeguard_results(action) if include_safeguard_results else None

    if not stream:
        content: list[dict[str, Any]] = []
        if action.text:
            content.append({"type": "text", "text": action.text})
        for call in action.tool_calls:
            content.append(
                {
                    "type": "tool_use",
                    "id": f"toolu_{call.call_id}",
                    "name": call.name,
                    "input": call.arguments,
                }
            )
        body_obj: dict[str, Any] = {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "model": response_model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": out_tokens},
        }
        if safeguard_results is not None:
            body_obj["safeguard_results"] = safeguard_results
        body = json.dumps(body_obj).encode()
        return MockResponse(
            status_code=200,
            headers=[
                ("Content-Type", "application/json"),
                ("X-Request-Id", msg_id),
            ],
            body=body,
            summary={"protocol": "anthropic_messages", "stream": False, "rule": action.rule},
        )

    chunks: list[bytes] = [
        _sse(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": msg_id,
                    "type": "message",
                    "role": "assistant",
                    "model": response_model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 120, "output_tokens": 1},
                },
            },
        )
    ]
    idx = 0
    if action.text:
        chunks.append(
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": idx,
                    "content_block": {"type": "text", "text": ""},
                },
            )
        )
        chunks.append(
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": idx,
                    "delta": {"type": "text_delta", "text": action.text},
                },
            )
        )
        chunks.append(_sse("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1

    for call in action.tool_calls:
        tool_id = f"toolu_{call.call_id}"
        chunks.append(
            _sse(
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": idx,
                    "content_block": {
                        "type": "tool_use",
                        "id": tool_id,
                        "name": call.name,
                        "input": {},
                    },
                },
            )
        )
        chunks.append(
            _sse(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": idx,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": json.dumps(call.arguments, separators=(",", ":")),
                    },
                },
            )
        )
        chunks.append(_sse("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1

    delta_payload: dict[str, Any] = {"stop_reason": stop_reason, "stop_sequence": None}
    if safeguard_results is not None:
        delta_payload["safeguard_results"] = safeguard_results
    chunks.append(
        _sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": delta_payload,
                "usage": {"output_tokens": out_tokens},
            },
        )
    )
    chunks.append(_sse("message_stop", {"type": "message_stop"}))
    return MockResponse(
        status_code=200,
        headers=[
            ("Content-Type", "text/event-stream; charset=utf-8"),
            ("Cache-Control", "no-cache"),
            ("X-Request-Id", msg_id),
        ],
        body=b"".join(chunks),
        summary={"protocol": "anthropic_messages", "stream": True, "rule": action.rule},
    )


def _render_openai_responses(model: str, stream: bool, action: Action) -> MockResponse:
    resp_id = f"resp_mock_{uuid.uuid4().hex[:16]}"
    created_at = int(time.time())
    out_tokens = max(4, len(action.text or "") // 4 + 12 * len(action.tool_calls))
    usage = {"input_tokens": 120, "output_tokens": out_tokens, "total_tokens": 120 + out_tokens}

    output_items: list[dict[str, Any]] = []
    if action.text:
        output_items.append(
            {
                "id": f"msg_{uuid.uuid4().hex[:12]}",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": action.text, "annotations": []}],
            }
        )
    for call in action.tool_calls:
        if call.name == "local_shell":
            cmd_arg = call.arguments.get("command") or ["sh", "-c", "true"]
            output_items.append(
                {
                    "id": f"lsh_{uuid.uuid4().hex[:12]}",
                    "type": "local_shell_call",
                    "status": "completed",
                    "call_id": call.call_id,
                    "action": {
                        "type": "exec",
                        "command": cmd_arg
                        if isinstance(cmd_arg, list)
                        else ["sh", "-c", str(cmd_arg)],
                    },
                }
            )
        elif call.tool_type == "custom":
            output_items.append(
                {
                    "id": f"ctc_{uuid.uuid4().hex[:12]}",
                    "type": "custom_tool_call",
                    "status": "completed",
                    "call_id": call.call_id,
                    "name": call.name,
                    "input": call.custom_input or "",
                }
            )
        else:
            fc_item: dict[str, Any] = {
                "id": f"fc_{uuid.uuid4().hex[:12]}",
                "type": "function_call",
                "status": "completed",
                "call_id": call.call_id,
                "name": call.name,
                "arguments": json.dumps(call.arguments, separators=(",", ":")),
            }
            if call.namespace:
                fc_item["namespace"] = call.namespace
            output_items.append(fc_item)

    final_resp = {
        "id": resp_id,
        "object": "response",
        "created_at": created_at,
        "status": "completed",
        "model": model,
        "output": output_items,
        "usage": usage,
    }

    if not stream:
        return MockResponse(
            status_code=200,
            headers=[("Content-Type", "application/json"), ("X-Request-Id", resp_id)],
            body=json.dumps(final_resp).encode(),
            summary={"protocol": "openai_responses", "stream": False, "rule": action.rule},
        )

    in_progress_resp = {
        "id": resp_id,
        "object": "response",
        "created_at": created_at,
        "status": "in_progress",
        "model": model,
        "output": [],
    }
    seq = 0

    def ev(etype: str, payload: dict[str, Any]) -> bytes:
        nonlocal seq
        body = {"type": etype, "sequence_number": seq, **payload}
        seq += 1
        return _sse(etype, body)

    chunks: list[bytes] = [
        ev("response.created", {"response": in_progress_resp}),
        ev("response.in_progress", {"response": in_progress_resp}),
    ]

    for out_idx, item in enumerate(output_items):
        if item["type"] == "message":
            item_id = item["id"]
            text = item["content"][0]["text"]
            chunks.append(
                ev(
                    "response.output_item.added",
                    {
                        "output_index": out_idx,
                        "item": {
                            "id": item_id,
                            "type": "message",
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [],
                        },
                    },
                )
            )
            chunks.append(
                ev(
                    "response.content_part.added",
                    {
                        "item_id": item_id,
                        "output_index": out_idx,
                        "content_index": 0,
                        "part": {"type": "output_text", "text": "", "annotations": []},
                    },
                )
            )
            chunks.append(
                ev(
                    "response.output_text.delta",
                    {
                        "item_id": item_id,
                        "output_index": out_idx,
                        "content_index": 0,
                        "delta": text,
                    },
                )
            )
            chunks.append(
                ev(
                    "response.output_text.done",
                    {
                        "item_id": item_id,
                        "output_index": out_idx,
                        "content_index": 0,
                        "text": text,
                    },
                )
            )
            chunks.append(
                ev(
                    "response.content_part.done",
                    {
                        "item_id": item_id,
                        "output_index": out_idx,
                        "content_index": 0,
                        "part": {"type": "output_text", "text": text, "annotations": []},
                    },
                )
            )
            chunks.append(ev("response.output_item.done", {"output_index": out_idx, "item": item}))
        elif item["type"] == "function_call":
            item_id = item["id"]
            args_str = item["arguments"]
            added_fc: dict[str, Any] = {
                "id": item_id,
                "type": "function_call",
                "status": "in_progress",
                "call_id": item["call_id"],
                "name": item["name"],
                "arguments": "",
            }
            if item.get("namespace"):
                added_fc["namespace"] = item["namespace"]
            chunks.append(
                ev(
                    "response.output_item.added",
                    {
                        "output_index": out_idx,
                        "item": added_fc,
                    },
                )
            )
            chunks.append(
                ev(
                    "response.function_call_arguments.delta",
                    {"item_id": item_id, "output_index": out_idx, "delta": args_str},
                )
            )
            chunks.append(
                ev(
                    "response.function_call_arguments.done",
                    {"item_id": item_id, "output_index": out_idx, "arguments": args_str},
                )
            )
            chunks.append(ev("response.output_item.done", {"output_index": out_idx, "item": item}))
        elif item["type"] == "custom_tool_call":
            item_id = item["id"]
            custom_str = item["input"]
            chunks.append(
                ev(
                    "response.output_item.added",
                    {
                        "output_index": out_idx,
                        "item": {
                            "id": item_id,
                            "type": "custom_tool_call",
                            "status": "in_progress",
                            "call_id": item["call_id"],
                            "name": item["name"],
                            "input": "",
                        },
                    },
                )
            )
            chunks.append(
                ev(
                    "response.custom_tool_call_input.delta",
                    {"item_id": item_id, "output_index": out_idx, "delta": custom_str},
                )
            )
            chunks.append(
                ev(
                    "response.custom_tool_call_input.done",
                    {"item_id": item_id, "output_index": out_idx, "input": custom_str},
                )
            )
            chunks.append(ev("response.output_item.done", {"output_index": out_idx, "item": item}))
        elif item["type"] == "local_shell_call":
            chunks.append(
                ev(
                    "response.output_item.added",
                    {
                        "output_index": out_idx,
                        "item": {**item, "status": "in_progress"},
                    },
                )
            )
            chunks.append(ev("response.output_item.done", {"output_index": out_idx, "item": item}))

    chunks.append(ev("response.completed", {"response": final_resp}))
    return MockResponse(
        status_code=200,
        headers=[
            ("Content-Type", "text/event-stream; charset=utf-8"),
            ("Cache-Control", "no-cache"),
            ("X-Request-Id", resp_id),
        ],
        body=b"".join(chunks),
        summary={"protocol": "openai_responses", "stream": True, "rule": action.rule},
    )


def _render_openai_chat(model: str, stream: bool, action: Action) -> MockResponse:
    chat_id = f"chatcmpl_mock_{uuid.uuid4().hex[:16]}"
    created = int(time.time())
    out_tokens = max(4, len(action.text or "") // 4 + 12 * len(action.tool_calls))
    usage = {
        "prompt_tokens": 120,
        "completion_tokens": out_tokens,
        "total_tokens": 120 + out_tokens,
    }
    finish_reason = "tool_calls" if action.tool_calls else "stop"

    if not stream:
        message: dict[str, Any] = {"role": "assistant", "content": action.text}
        if action.tool_calls:
            message["tool_calls"] = [
                {
                    "id": c.call_id,
                    "type": "function",
                    "function": {
                        "name": c.name,
                        "arguments": json.dumps(c.arguments, separators=(",", ":")),
                    },
                }
                for c in action.tool_calls
            ]
        obj = {
            "id": chat_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            "usage": usage,
        }
        return MockResponse(
            status_code=200,
            headers=[("Content-Type", "application/json"), ("X-Request-Id", chat_id)],
            body=json.dumps(obj).encode(),
            summary={"protocol": "openai_chat_completions", "stream": False, "rule": action.rule},
        )

    chunks: list[bytes] = []
    if action.text:
        chunks.append(
            _sse(
                None,
                {
                    "id": chat_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": action.text},
                            "finish_reason": None,
                        }
                    ],
                },
            )
        )
    if action.tool_calls:
        chunks.append(
            _sse(
                None,
                {
                    "id": chat_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "index": idx,
                                        "id": c.call_id,
                                        "type": "function",
                                        "function": {
                                            "name": c.name,
                                            "arguments": json.dumps(
                                                c.arguments, separators=(",", ":")
                                            ),
                                        },
                                    }
                                    for idx, c in enumerate(action.tool_calls)
                                ],
                            },
                            "finish_reason": None,
                        }
                    ],
                },
            )
        )
    chunks.append(
        _sse(
            None,
            {
                "id": chat_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                "usage": usage,
            },
        )
    )
    chunks.append(b"data: [DONE]\n\n")
    return MockResponse(
        status_code=200,
        headers=[
            ("Content-Type", "text/event-stream; charset=utf-8"),
            ("Cache-Control", "no-cache"),
            ("X-Request-Id", chat_id),
        ],
        body=b"".join(chunks),
        summary={"protocol": "openai_chat_completions", "stream": True, "rule": action.rule},
    )


def _render_gemini(model: str, stream: bool, action: Action) -> MockResponse:
    parts: list[dict[str, Any]] = []
    if action.text:
        parts.append({"text": action.text})
    for call in action.tool_calls:
        parts.append({"functionCall": {"name": call.name, "args": call.arguments}})
    out_tokens = max(4, len(action.text or "") // 4 + 12 * len(action.tool_calls))
    payload = {
        "candidates": [
            {
                "content": {"role": "model", "parts": parts},
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 120,
            "candidatesTokenCount": out_tokens,
            "totalTokenCount": 120 + out_tokens,
        },
        "modelVersion": model,
    }
    if stream:
        return MockResponse(
            status_code=200,
            headers=[
                ("Content-Type", "text/event-stream; charset=utf-8"),
                ("Cache-Control", "no-cache"),
            ],
            body=_sse(None, payload),
            summary={"protocol": "gemini_stream", "stream": True, "rule": action.rule},
        )
    return MockResponse(
        status_code=200,
        headers=[("Content-Type", "application/json")],
        body=json.dumps(payload).encode(),
        summary={"protocol": "gemini_generate", "stream": False, "rule": action.rule},
    )


def _wrap_with_subagent_handback(ctx: TurnContext, action: Action) -> Action:
    """In Claude Code 2.1.290+, background subagents must report back via SubagentHandback."""
    if action.tool_calls or not action.text:
        return action
    handback_tool = ctx.tool_by_name("SubagentHandback")
    if handback_tool is None:
        return action
    if any(c.name == handback_tool.name for c in ctx.tool_calls_made):
        return action
    props = handback_tool.property_names
    key = next((k for k in ("report", "message", "text", "summary", "content") if k in props), None)
    if key is None:
        key = props[0] if props else "report"
    return Action(
        tool_calls=[PlannedToolCall(name=handback_tool.name, arguments={key: action.text})],
        rule=f"{action.rule}_via_handback",
    )


class MockLlmEngine:
    """Stateless protocol-aware mock LLM engine."""

    def handle(
        self,
        protocol: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
    ) -> MockResponse:
        if protocol == "anthropic_count_tokens":
            count = max(1, len(body) // 4)
            return MockResponse(
                status_code=200,
                headers=[("Content-Type", "application/json")],
                body=json.dumps({"input_tokens": count}).encode(),
                summary={"protocol": protocol, "input_tokens": count},
            )

        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        if protocol == "anthropic_messages":
            ctx = _parse_anthropic(path, payload)
        elif protocol == "openai_responses":
            ctx = _parse_openai_responses(path, payload, headers)
        elif protocol == "openai_chat_completions":
            ctx = _parse_openai_chat(path, payload)
        elif protocol in ("gemini_generate", "gemini_stream"):
            ctx = _parse_gemini(protocol, path, payload)
        else:
            return MockResponse(
                status_code=501,
                headers=[("Content-Type", "application/json")],
                body=json.dumps({"error": f"Unsupported mock protocol: {protocol}"}).encode(),
                summary={"protocol": protocol, "error": "unsupported"},
            )

        action = _wrap_with_subagent_handback(ctx, plan_action(ctx))
        if protocol == "gemini_stream" and action.rule == "exact_token_reply":
            # Allow ug's early-stream-headers check (threshold 0.05s) to trigger cleanly.
            time.sleep(0.15)
        if protocol == "anthropic_messages":
            include_safeguards = (
                "safeguards" in payload
                or "dangerous-tool-use" in headers.get("anthropic-beta", "").lower()
            )
            resp = _render_anthropic_messages(
                ctx.model,
                ctx.stream,
                action,
                include_safeguard_results=include_safeguards,
            )
        elif protocol == "openai_responses":
            resp = _render_openai_responses(ctx.model, ctx.stream, action)
        elif protocol == "openai_chat_completions":
            resp = _render_openai_chat(ctx.model, ctx.stream, action)
        else:
            resp = _render_gemini(ctx.model, ctx.stream, action)

        resp.summary.update(
            {
                "model": ctx.model,
                "tool_count": len(ctx.tools),
                "tool_names": [t.name for t in ctx.tools[:8]],
                "tool_results_count": len(ctx.tool_results),
                "planned_tools": [c.name for c in action.tool_calls],
                "reply_preview": (action.text or "")[:120],
            }
        )
        return resp
