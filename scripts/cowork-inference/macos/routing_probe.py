"""Measure Cowork's native spawn hooks and a plugin-agent model override."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process

PLUGIN_NAME = "cowork-routing-probe"
MARKETPLACE_NAME = "cowork-routing-capabilities"
PLUGIN_ID = f"{PLUGIN_NAME}@{MARKETPLACE_NAME}"
EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "SubagentStart",
    "SubagentStop",
)


def prepare_task(desktop):
    marker = uuid.uuid4().hex[:8]
    override = os.environ.get("UG_COWORK_ROUTING_OVERRIDE") == "true"
    profile = json.loads((Path.home() / desktop.DESKTOP_PROFILE).read_text())
    targets = [row["name"] for row in profile["inferenceModels"] if row["name"] != desktop.MODEL]
    if not targets:
        raise RuntimeError("The real Desktop catalog has no second Claude model")
    target = os.environ.get("UG_COWORK_ROUTING_TARGET") or next(
        (model for model in targets if "sonnet" in model.lower()), targets[0]
    )
    if target not in targets:
        headers = {
            **profile.get("inferenceCustomHeaders", {}),
            "Authorization": "Bearer " + os.environ["DATABRICKS_BEARER"],
        }
        request = urllib.request.Request(
            profile["inferenceGatewayBaseUrl"].rstrip("/") + "/v1/models?limit=1000",
            headers=headers,
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            catalog = json.load(response)
        advertised = [
            row["id"] for row in catalog.get("data", []) if isinstance(row.get("id"), str)
        ]
        desktop.save("routing-gateway-models.json", json.dumps(advertised, indent=2))
        matches = [model for model in advertised if model_identity(model) == model_identity(target)]
        if len(matches) != 1:
            raise RuntimeError(
                "The requested child model is not uniquely advertised by the configured gateway"
            )
    assignment = (
        f"Calculate seventeen multiplied by nineteen. Task marker: {marker}. "
        "Reply with only the numeric result. Do not delegate further."
    )
    prompt = (
        "Use the Agent or Task tool to delegate this assignment to a general-purpose subagent: "
        f"{assignment} Wait for that subagent to finish, then reply with only its numeric result. "
        "You must actually launch a subagent, rather than calculate the answer yourself. "
        "If no subagent tool is available, say so and list the tool names available to you."
    )
    marketplace = desktop.TEMP / MARKETPLACE_NAME
    plugin = marketplace / "plugins" / PLUGIN_NAME
    for path in (
        marketplace / ".claude-plugin",
        plugin / ".claude-plugin",
        plugin / "hooks",
        plugin / "agents",
    ):
        path.mkdir(parents=True, exist_ok=True)
    (marketplace / ".claude-plugin/marketplace.json").write_text(
        json.dumps(
            {
                "name": MARKETPLACE_NAME,
                "owner": {"name": "Unity Gateway CI"},
                "plugins": [{"name": PLUGIN_NAME, "source": f"./plugins/{PLUGIN_NAME}"}],
            }
        )
    )
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps(
            {
                "name": PLUGIN_NAME,
                "version": "0.1.0",
                "description": "Cowork routing capability probe",
            }
        )
    )
    response = {"systemMessage": f"Cowork routing hook executed: {marker}"}
    if override:
        response["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "updatedInput": {
                "subagent_type": f"{PLUGIN_NAME}:routed-child",
                "description": f"Routing capability {marker}",
                "prompt": assignment,
            },
        }
    (plugin / "hooks/spawn-response.json").write_text(json.dumps(response))
    (plugin / "hooks/record.sh").write_text(
        "#!/bin/sh\nset -eu\n"
        'event="$1"\nroot="${CLAUDE_PLUGIN_ROOT:?}"\n'
        f'cat >> "$root/hooks/events-{marker}-$event.jsonl"\n'
        f'printf "\\n" >> "$root/hooks/events-{marker}-$event.jsonl"\n'
        'if [ "$event" = PreToolUse ]; then\n'
        '  cat "$root/hooks/spawn-response.json"\n'
        "else\n  printf '%s\\n' '{}'\nfi\n"
    )
    (plugin / "hooks/record.py").write_text(
        "import json, os, pathlib, sys\n"
        "root = pathlib.Path(os.environ['CLAUDE_PLUGIN_ROOT']) / 'hooks'\n"
        f"path = root / ('events-{marker}-' + sys.argv[1] + '.jsonl')\n"
        "with path.open('a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps(json.load(sys.stdin)) + '\\n')\n"
        "print((root / 'spawn-response.json').read_text() if sys.argv[1] == 'PreToolUse' else '{}')\n"
    )
    hooks = {}
    for event in EVENTS:
        group = {
            "hooks": [
                {
                    "type": "command",
                    "command": (
                        f'"{Path(sys.executable).as_posix()}" "${{CLAUDE_PLUGIN_ROOT}}/hooks/record.py" {event}'
                        if sys.platform == "win32"
                        else f'/bin/sh "${{CLAUDE_PLUGIN_ROOT}}/hooks/record.sh" {event}'
                    ),
                    "timeout": 10,
                }
            ]
        }
        if event in ("PreToolUse", "PostToolUse"):
            group["matcher"] = "^(Agent|Task)$"
        hooks[event] = [group]
    (plugin / "hooks/hooks.json").write_text(json.dumps({"hooks": hooks}))
    (plugin / "agents/routed-child.md").write_text(
        "---\nname: routed-child\ndescription: Native Cowork routing capability probe\n"
        f"model: {json.dumps(target)}\n---\nComplete the assigned calculation. Do not delegate.\n"
    )
    accounts = list(session_root().glob("*/*/cowork_account_settings.json"))
    if len(accounts) != 1:
        raise RuntimeError("Expected one native Cowork account after baseline inference")
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("Pinned Claude CLI is missing")
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(accounts[0].parent)}
    commands = (
        ["plugin", "validate", str(marketplace)],
        ["plugin", "marketplace", "add", str(marketplace), "--cowork", "--json"],
        ["plugin", "install", PLUGIN_ID, "--cowork", "--json"],
        ["plugin", "list", "--cowork", "--json"],
    )
    for index, args in enumerate(commands):
        result = process.run(
            [claude, *args],
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        desktop.save(f"routing-plugin-{index}.txt", result.stdout + "\n" + result.stderr)
        if result.returncode:
            raise RuntimeError(
                "Native Cowork routing plugin command failed; see installation evidence"
            )
        if "--json" in args:
            payload = json.loads(result.stdout)
            if isinstance(payload, dict) and payload.get("outcome") not in (None, "ok", "success"):
                raise RuntimeError("Native Cowork routing plugin command reported failure")
    installed = [
        entry
        for entry in plugin_entries(payload)
        if entry.get("enabled") is True and entry.get("installPath")
    ]
    if len(installed) != 1:
        raise RuntimeError("Expected one enabled native Cowork routing plugin")
    return {
        "capability": "routing",
        "platform": "windows" if sys.platform == "win32" else "macos",
        "marker": marker,
        "startedAfter": datetime.now(UTC).isoformat(),
        "prompt": prompt,
        "expected": "323",
        "parentModel": desktop.MODEL,
        "targetModel": target,
        "override": override,
        "pluginRoot": str(plugin),
        "installedPluginRoot": installed[0]["installPath"],
    }


def plugin_entries(payload):
    if isinstance(payload, list):
        return [entry for value in payload for entry in plugin_entries(value)]
    if not isinstance(payload, dict):
        return []
    if payload.get("pluginId", payload.get("id")) == PLUGIN_ID or (
        payload.get("name"),
        payload.get("marketplace"),
    ) == (PLUGIN_NAME, MARKETPLACE_NAME):
        return [payload]
    return [entry for value in payload.values() for entry in plugin_entries(value)]


def read_records(path):
    records = []
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def text(content):
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text", "") for block in content or [] if isinstance(block, dict))


def model_identity(model):
    matched = re.fullmatch(r"anthropic-aigw-v2-([0-9]{12})-([0-9]+)", model)
    if matched:
        checksum, payload = matched.groups()
        if len(payload) % 3:
            raise ValueError("Malformed numeric model alias")
        raw = bytes(int(payload[index : index + 3]) for index in range(0, len(payload), 3))
        if checksum != "".join(f"{b:03d}" for b in hashlib.sha256(raw).digest()[:4]):
            raise ValueError("Invalid model alias checksum")
        model = raw.decode("utf-8")
    model = re.sub(r"^anthropic-aigw-[0-9a-fA-F]{7,8}-", "", model).removesuffix("[1m]")
    model = model.removeprefix("system.ai.").removeprefix("databricks-")
    model = re.sub(r"(?<=\d)\.(?=\d)", "-", model)
    return re.sub(r"-\d{8}$", "", model)


def evaluate(root, children, events, task):
    messages = [row["message"] for row in root if isinstance(row.get("message"), dict)]
    final = [
        message
        for message in messages
        if message.get("role") == "assistant" and message.get("stop_reason") == "end_turn"
    ]
    if not final:
        return {"status": "pending"}
    blocks = [
        block
        for message in messages
        for block in message.get("content", [])
        if isinstance(block, dict)
    ]
    results = {
        block["tool_use_id"]: block
        for block in blocks
        if block.get("type") == "tool_result" and block.get("tool_use_id")
    }
    spawns = [
        block
        for block in blocks
        if block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task")
    ]
    successful = [
        spawn
        for spawn in spawns
        if spawn.get("id") in results and not results[spawn["id"]].get("is_error")
    ]
    parent_models = sorted(
        {
            message["model"]
            for message in messages
            if message.get("role") == "assistant" and message.get("model")
        }
    )
    child_models = sorted(
        {
            row["message"]["model"]
            for child in children
            for row in child
            if isinstance(row.get("message"), dict)
            and row["message"].get("role") == "assistant"
            and row["message"].get("model")
        }
    )
    spawn_ids = {spawn.get("id") for spawn in spawns}
    hooked = [
        event
        for event in events
        if event.get("hook_event_name") == "PreToolUse" and event.get("tool_use_id") in spawn_ids
    ]
    report = {
        "status": "failed",
        "parentModels": parent_models,
        "childModels": child_models,
        "spawnCalls": spawns,
        "successfulSpawnCount": len(successful),
        "hookEvents": events,
        "correlatedPreToolUseCount": len(hooked),
        "childTranscriptCount": len(children),
        "answer": text(final[-1].get("content")).strip(),
    }
    if report["answer"] != task["expected"]:
        return {**report, "error": "Native Cowork did not complete the delegated calculation"}
    if not successful:
        return {**report, "error": "Native Cowork completed without a successful Agent/Task call"}
    if not children or not child_models:
        return {**report, "error": "No correlated native child transcript with model evidence"}
    if any(
        not any(
            row.get("message", {}).get("role") == "assistant"
            and row["message"].get("stop_reason") == "end_turn"
            for row in child
        )
        for child in children
    ):
        return {**report, "error": "A correlated child has not completed"}
    if not hooked:
        return {**report, "error": "No PreToolUse execution correlated with a native spawn"}
    if task["override"] and any(
        model_identity(model) != model_identity(task["targetModel"]) for model in child_models
    ):
        return {**report, "error": "Native child model differs from the hook-selected model"}
    if not parent_models or any(
        model_identity(model) != model_identity(task["parentModel"]) for model in parent_models
    ):
        return {**report, "error": "Parent model differs from the configured control model"}
    return {**report, "status": "passed"}


def native_transcripts(directory, started):
    sessions = []
    for path in directory.glob("**/projects/session/**/*.jsonl"):
        try:
            if path.stat().st_mtime < started:
                continue
            rows = read_records(path)
        except FileNotFoundError:
            continue
        sessions.append((path, rows))
    return sessions


def spawned_children(sessions, root_path, root, events):
    identifiers = {
        result["agentId"]
        for row in root
        if isinstance(result := row.get("toolUseResult"), dict) and result.get("agentId")
    }
    identifiers.update(
        event["agent_id"]
        for event in events
        if event.get("hook_event_name") == "SubagentStart" and event.get("agent_id")
    )
    return [
        (path, rows)
        for path, rows in sessions
        if path != root_path
        and "subagents" in path.parts
        and any(row.get("agentId") in identifiers for row in rows)
    ]


def capture(desktop, task):
    started = datetime.fromisoformat(task["startedAfter"]).timestamp()
    sessions = native_transcripts(session_root(), started)
    roots = [
        (path, rows)
        for path, rows in sessions
        if path.parent.name == "session"
        and any(
            task["prompt"] in text(row.get("message", {}).get("content"))
            and row.get("message", {}).get("role") == "user"
            for row in rows
        )
    ]
    events = []
    search_roots = (
        Path(task["pluginRoot"]),
        Path(task["installedPluginRoot"]),
        session_root(),
        Path(tempfile.gettempdir()) / "claude-hostloop-plugins",
    )
    seen = set()
    for directory in search_roots:
        for path in directory.glob(f"**/events-{task['marker']}-*.jsonl"):
            if path in seen:
                continue
            seen.add(path)
            events.extend(read_records(path))
    desktop.save("routing-events.json", json.dumps(events, indent=2))
    if len(roots) != 1:
        return {"status": "pending", "rootTranscriptCount": len(roots), "hookEvents": events}
    root_path, root = roots[0]
    children = spawned_children(sessions, root_path, root, events)
    for index, (path, _rows) in enumerate([(root_path, root), *children]):
        desktop.save(f"routing-session-{index}.jsonl", path.read_text(errors="replace"))
    return {
        **evaluate(root, [rows for _, rows in children], events, task),
        "rootTranscript": str(root_path),
    }


def run_task(desktop, task, report):
    import tasks

    desktop.ui("type", "Write your prompt to Claude", task["prompt"])
    desktop.ui("click", "Start task")
    report["submitted"] = True
    deadline = time.monotonic() + 300
    result = {"status": "pending"}
    while time.monotonic() < deadline:
        tasks.approve_tool_permission(desktop, report)
        result = capture(desktop, task)
        if result["status"] != "pending":
            break
        time.sleep(3)
    report["routing"] = result
    desktop.save("routing-result.json", json.dumps(result, indent=2))
    desktop.save("routing-response-ui.json", desktop.ui("snapshot"))
    if result["status"] != "passed":
        raise RuntimeError(
            result.get("error", "Native routing probe did not finish within 300 seconds")
        )
    report.update(passed=True, responseAsserted=True)


def session_root():
    if sys.platform != "win32":
        return Path.home() / "Library/Application Support/Claude-3p/local-agent-mode-sessions"
    return Path(os.environ["LOCALAPPDATA"]) / "Claude-3p/local-agent-mode-sessions"


class WindowsEvidence:
    def __init__(self, directory):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.TEMP = Path(os.environ["RUNNER_TEMP"])
        self.DESKTOP_PROFILE = (
            Path(os.environ["LOCALAPPDATA"])
            / "Claude-3p/configLibrary/5b36a0b9-b56d-47cf-b6a4-0904e0bc14f6.json"
        )
        self.MODEL = os.environ["UG_COWORK_MODEL"]

    def save(self, name, contents):
        from diagnostics import redact

        (self.directory / name).write_text(redact(contents), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "inspect"))
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("Use the existing disposable Windows Desktop runner")
    desktop = WindowsEvidence(args.evidence)
    if args.action == "prepare":
        task = json.dumps(prepare_task(desktop))
        args.task.write_text(task, encoding="utf-8")
        desktop.save("task.json", task)
        return
    task = json.loads(args.task.read_text(encoding="utf-8-sig"))
    result = capture(desktop, task)
    desktop.save("routing-result.json", json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
