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


def _strip_system_reminders(text: str) -> str:
    return re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip()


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
                    # Claude injects "Base directory for this skill: ..." alongside tool_result.
                    if cleaned:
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


def _parse_openai_responses(path: str, payload: dict[str, Any]) -> TurnContext:
    model = str(payload.get("model") or "gpt-mock")
    stream = bool(payload.get("stream", False))
    system_text = str(payload.get("instructions") or "")

    tools: list[ToolSpec] = []
    for item in payload.get("tools") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not name and isinstance(item.get("function"), dict):
            name = item["function"].get("name")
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

    raw_input = payload.get("input")
    if isinstance(raw_input, str):
        user_messages.append(raw_input)
    elif isinstance(raw_input, list):
        for item in raw_input:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            role = item.get("role")
            if itype == "function_call":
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
            elif itype == "function_call_output":
                cid = str(item.get("call_id") or "")
                out_raw = item.get("output", "")
                out_text = (
                    out_raw
                    if isinstance(out_raw, str)
                    else _extract_text_from_content(out_raw) or json.dumps(out_raw)
                )
                tool_results.append(
                    ToolResultRecord(
                        call_id=cid,
                        tool_name=call_id_to_name.get(cid, ""),
                        content=out_text,
                    )
                )
            elif role == "user":
                text = _extract_text_from_content(item.get("content", ""))
                cleaned = _strip_system_reminders(text)
                if cleaned:
                    # Skip Codex's injected AGENTS.md / environment_context boilerplate items.
                    if cleaned.startswith(("# AGENTS.md", "<environment_context>", "<permissions")):
                        system_text = (system_text + "\n" + cleaned).strip()
                    else:
                        user_messages.append(cleaned)
                        tool_calls_made = []
                        tool_results = []
            elif role in ("system", "developer"):
                text = _extract_text_from_content(item.get("content", ""))
                if text:
                    system_text = (system_text + "\n" + text).strip()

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
    "shell",
    "Bash",
    "bash",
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
    text = raw.strip()
    if not text:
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
    # Strip trailing system-reminder tags
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip()
    # Strip line-number prefixes like "     1→foo" or "1\tfoo" or "1: foo"
    lines = text.splitlines()
    cleaned_lines: list[str] = []
    for line in lines:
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
        # Quoted path (supports spaces like "/tmp/.../project with spaces/input-abc.txt")
        r"(?i)read\s+(?:the\s+)?(?:local\s+)?file\s+[`'\"]([^`'\"\r\n]+\.(?:txt|md|json|yaml|yml|py))[`'\"]",
        r"(?i)read\s+(?:the\s+)?(?:local\s+)?file\s+([^\r\n`'\"]+\.(?:txt|md|json|yaml|yml|py))(?=\s+using\b|\s+in\b|\s*$|[.,;:])",
        r"(?i)(?:use\s+the\s+read\s+tool\s+to\s+read|open|inspect)\s+[`'\"]?([^\s`'\"]+\.(?:txt|md|json|yaml|yml|py))[`'\"]?",
        r"((?:[A-Za-z]:\\|/)[^\r\n`'\"]*?input-[A-Za-z0-9_-]+\.txt)",
        r"((?:[A-Za-z]:\\|/)[^\s`'\"]+\.(?:txt|md|json))",
        r"\b(input-[A-Za-z0-9_-]+\.txt)\b",
        r"\b(input\.txt)\b",
        r"\b(references?/[A-Za-z0-9_.-]+\.(?:md|txt|json))\b",
    )
    for pat in patterns:
        match = re.search(pat, prompt)
        if match:
            candidate = match.group(1).strip().rstrip(".,;:")
            if candidate:
                return candidate
    return None


def _build_read_call(ctx: TurnContext, file_path: str) -> PlannedToolCall | None:
    read_tool = _find_tool(ctx, _READ_TOOL_NAMES)
    if read_tool is not None:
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
                return PlannedToolCall(name=read_tool.name, arguments={key: file_path})
        default_key = props[0] if props else "file_path"
        return PlannedToolCall(name=read_tool.name, arguments={default_key: file_path})

    shell_tool = _find_tool(ctx, _SHELL_TOOL_NAMES)
    if shell_tool is not None:
        props = shell_tool.property_names
        is_windows = bool(re.match(r"^[A-Za-z]:\\", file_path))
        cmd_str = f'type "{file_path}"' if is_windows else f'cat "{file_path}"'
        if "cmd" in props:
            return PlannedToolCall(name=shell_tool.name, arguments={"cmd": cmd_str})
        if "command" in props:
            param_schema = (shell_tool.parameters.get("properties") or {}).get("command", {})
            if param_schema.get("type") == "array":
                cmd_val: Any = ["cmd", "/c", cmd_str] if is_windows else ["cat", file_path]
            else:
                cmd_val = cmd_str
            return PlannedToolCall(name=shell_tool.name, arguments={"command": cmd_val})
        default_key = props[0] if props else "command"
        return PlannedToolCall(name=shell_tool.name, arguments={default_key: cmd_str})
    return None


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
    elif "name" in props:
        args["name"] = description

    if "subagent_type" in props:
        args["subagent_type"] = subagent_type
    elif "agent_type" in props:
        args["agent_type"] = subagent_type

    return PlannedToolCall(name=tool.name, arguments=args)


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
        # Direct mention of full tool name or leaf tool name (e.g. describe_fixture, read_fixture, web_search)
        leaf = tlower.split("__")[-1]
        if tlower in prompt_lower or (len(leaf) >= 6 and leaf in prompt_lower):
            if "mcp" in tlower or leaf in ("describe_fixture", "read_fixture", "web_search"):
                matched.append(tool)
    return matched


def _build_mcp_args(tool: ToolSpec, prompt: str) -> dict[str, Any]:
    props = tool.property_names
    args: dict[str, Any] = {}
    run_id_match = re.search(r"run_id\s*[=:]\s*['\"]?([A-Za-z0-9_.-]+)['\"]?", prompt)
    if "run_id" in props and run_id_match:
        args["run_id"] = run_id_match.group(1)
    if "query" in props:
        args["query"] = "Databricks documentation"
    elif "search_query" in props:
        args["search_query"] = "Databricks documentation"
    elif "q" in props:
        args["q"] = "Databricks documentation"
    return args


def plan_action(ctx: TurnContext) -> Action:
    """Decide the deterministic assistant text reply or tool call(s) for the current turn."""
    prompt = ctx.latest_user_prompt
    all_user = prompt
    full_context = f"{prompt}\n{ctx.system_text}"
    called_names = {c.name for c in ctx.tool_calls_made}

    # ------------------------------------------------------------------
    # 1. Explicit "Do not use tools" or direct deterministic replies
    # ------------------------------------------------------------------
    if "forty-eight thousand two hundred thirteen" in all_user.lower():
        return Action(text="48213", rule="cowork_digits")

    # ------------------------------------------------------------------
    # 2. Subagent CHILD arithmetic reply (e.g. ug_<id>=<n>)
    # ------------------------------------------------------------------
    subagent_reply_pat = re.search(r"(ug_[A-Za-z0-9_-]+)\s*=\s*<[^>]+>", all_user)
    is_parent_spawn_request = bool(
        re.search(
            r"(?i)(spawn\s+(?:exactly\s+one\s+)?subagent|do\s+not\s+calculate\s+it\s+yourself|delegate\s+to\s+a\s+.*subagent|do\s+not\s+read\s+the\s+file\s+yourself|actually\s+launch\s+a\s+subagent)",
            all_user,
        )
    )
    if subagent_reply_pat and not is_parent_spawn_request:
        val = _eval_simple_arithmetic(all_user)
        if val is not None:
            return Action(text=f"{subagent_reply_pat.group(1)}={val}", rule="subagent_child_calc")

    token_reply = re.search(
        r"(?i)reply\s+with\s+exactly\s+this\s+token\s+and\s+nothing\s+else:\s*([^\s\"'.?!]+)",
        all_user,
    )
    if token_reply:
        return Action(text=token_reply.group(1), rule="exact_token_reply")

    exact_reply = re.search(
        r"(?i)reply\s+with\s+exactly\s+[\"']?([^\s\"'.?!]+)[\"']?\s+and\s+nothing\s+else",
        all_user,
    )
    if exact_reply and "subagent" not in all_user.lower():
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
                    tool_calls=[PlannedToolCall(name=wait_tool.name, arguments=args)],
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
            url_match = re.search(
                r"https://[^\s\"'<>)\]]*databricks\.com[^\s\"'<>)\]]*", combined_results
            )
            if url_match:
                return Action(text=url_match.group(0).rstrip(".,;:"), rule="mcp_databricks_url")

        # 3e. Subagent tool completed -> return child's answer
        if last_result.tool_name in (*_SUBAGENT_TOOL_NAMES, *_WAIT_TOOL_NAMES):
            # If user asked to resume the same child via SendMessage, handle SendMessage turn
            if (
                ("sendmessage" in prompt.lower() or "resume" in prompt.lower())
                and ctx.tool_by_name("SendMessage")
                and "SendMessage" not in called_names
            ):
                pass
            else:
                return Action(
                    text=_extract_subagent_result(last_result.content),
                    rule="subagent_final_answer",
                )

        # 3f. File / shell / skill reference read completed -> return extracted value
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

    # 4a. Copilot parallel subagents ("two" explore `task` calls)
    if (
        re.search(r"(?i)\btwo\b", all_user)
        and "explore" in all_user.lower()
        and ctx.tool_by_name("task") is not None
    ):
        task_tool = ctx.tool_by_name("task")
        assert task_tool is not None
        return Action(
            tool_calls=[
                _build_subagent_call(
                    task_tool,
                    "Inspect the workspace files (task 1). Reply with TASK1_OK.",
                    description="explore-1",
                    subagent_type="explore",
                ),
                _build_subagent_call(
                    task_tool,
                    "Inspect the workspace files (task 2). Reply with TASK2_OK.",
                    description="explore-2",
                    subagent_type="explore",
                ),
            ],
            rule="copilot_parallel_subagents",
        )

    # 4b. Subagent delegation (Smart Routing / Cowork / Codex v2)
    if is_parent_spawn_request:
        subagent_tool = _find_tool(ctx, _SUBAGENT_TOOL_NAMES)
        if subagent_tool is not None:
            task_name_match = re.search(r'(?i)task\s+name\s+["\']([^"\']+)["\']', all_user)
            desc = task_name_match.group(1) if task_name_match else "delegated-task"
            # Build clean child prompt without "spawn a subagent" so child executes directly!
            if subagent_reply_pat:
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
                        f"Read the local file {file_path} using a tool. "
                        "Reply with only its contents."
                    )
                else:
                    child_prompt = "Complete the delegated task and reply with OK."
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
        # If skill body was already inlined in prompt/system (Codex/Antigravity), check for reference file or MCP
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


def _normalize_anthropic_response_model(model: str) -> str:
    """Mirror real AWS Bedrock Anthropic gateway responses that strip regional prefixes."""
    normalized = re.sub(r"^(?:us|eu|ap|global)\.anthropic\.", "", model)
    return re.sub(r"-v\d+:\d+$", "", normalized)


def _render_anthropic_messages(model: str, stream: bool, action: Action) -> MockResponse:
    msg_id = f"msg_mock_{uuid.uuid4().hex[:16]}"
    response_model = _normalize_anthropic_response_model(model)
    stop_reason = "tool_use" if action.tool_calls else "end_turn"
    out_tokens = max(4, len(action.text or "") // 4 + 12 * len(action.tool_calls))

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
        body_obj = {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "model": response_model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": out_tokens},
        }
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

    chunks.append(
        _sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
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
        output_items.append(
            {
                "id": f"fc_{uuid.uuid4().hex[:12]}",
                "type": "function_call",
                "status": "completed",
                "call_id": call.call_id,
                "name": call.name,
                "arguments": json.dumps(call.arguments, separators=(",", ":")),
            }
        )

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
            chunks.append(
                ev(
                    "response.output_item.added",
                    {
                        "output_index": out_idx,
                        "item": {
                            "id": item_id,
                            "type": "function_call",
                            "status": "in_progress",
                            "call_id": item["call_id"],
                            "name": item["name"],
                            "arguments": "",
                        },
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
            ctx = _parse_openai_responses(path, payload)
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

        action = plan_action(ctx)
        if protocol == "gemini_stream" and action.rule == "exact_token_reply":
            # Allow ug's early-stream-headers check (threshold 0.05s) to trigger cleanly.
            time.sleep(0.15)
        if protocol == "anthropic_messages":
            resp = _render_anthropic_messages(ctx.model, ctx.stream, action)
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
                "tool_results_count": len(ctx.tool_results),
                "planned_tools": [c.name for c in action.tool_calls],
                "reply_preview": (action.text or "")[:120],
            }
        )
        return resp
