"""Assert completed Desktop tasks against their native session transcripts."""

import argparse
import hashlib
import json
import ntpath
import posixpath
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote_plus, urlparse

DATABRICKS_HOSTS = {"databricks.com", "www.databricks.com"}


def content_blocks(content):
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def content_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(
        block["text"]
        for block in content_blocks(content)
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def command_output(row, action):
    command = row.get("local_command_run") or row.get("commandRun") or {}
    if (
        not isinstance(command, dict)
        or command.get("command") not in {"smart-router", "ug:smart-router"}
        or command.get("args") != action
    ):
        return None
    message = row.get("message")
    if (
        row.get("type") == "assistant"
        and isinstance(message, dict)
        and message.get("model") == "<synthetic>"
    ):
        return content_text(message.get("content"))
    if row.get("type") == "system" and row.get("subtype") == "local_command":
        output = row.get("content")
        if (
            isinstance(output, str)
            and output.startswith("<local-command-stdout>")
            and output.endswith("</local-command-stdout>")
        ):
            return output.removeprefix("<local-command-stdout>").removesuffix(
                "</local-command-stdout>"
            )
    return None


def databricks_urls(text):
    """Official Databricks URLs without Markdown, trailing slashes, or search attribution."""
    urls = set()
    for url in re.findall(r"https?://[^\s)<>\]`*\"']+", text):
        url = url.rstrip(".,;:/")
        try:
            parsed = urlparse(url)
            hostname = parsed.hostname
        except ValueError:  # e.g. an unclosed IPv6 bracket in search text
            continue
        if hostname in DATABRICKS_HOSTS:
            query = "&".join(
                part
                for part in parsed.query.split("&")
                if unquote_plus(part.partition("=")[0]).lower() != "utm_source"
            )
            urls.add(parsed._replace(path=parsed.path.rstrip("/"), query=query).geturl())
    return urls


def offered_deferred_tools(records):
    """Tool names the session announced as deferred, or None when it announced none."""
    deltas = [
        record["attachment"]
        for record in records
        if isinstance(record, dict)
        and isinstance(record.get("attachment"), dict)
        and record["attachment"].get("type") == "deferred_tools_delta"
    ]
    if not deltas:
        return None
    return {
        name
        for delta in deltas
        for key in ("addedNames", "readdedNames")
        if isinstance(delta.get(key), list)
        for name in delta[key]
        if isinstance(name, str)
    }


def evaluate_mcp(answer, calls, results, task, blocks, records):
    # Desktop names connector tools mcp__<connector>__<tool>.
    tool_name = f"mcp__{task['mcpServer']}__{task['mcpTool']}"
    offered = offered_deferred_tools(records)
    attempted = any(
        block.get("type") == "tool_use" and block.get("name") == tool_name for block in blocks
    )
    if offered is not None and tool_name not in offered and not attempted:
        # Desktop can start a session without a connector that is connecting at the same time.
        return {
            "status": "failed",
            "error": f"{task['mcpServer']} connector not attached to session (Desktop race)",
            "connectorAttached": False,
            "answer": answer,
        }
    searches = [
        call
        for call in calls
        if call.get("name") == tool_name
        and isinstance(call["input"].get("query"), str)
        and call["input"]["query"].strip()
    ]
    found = {
        call["id"]: databricks_urls(content_text(results[call["id"]].get("content", [])))
        for call in searches
    }
    if not any(found.values()):
        return {
            "status": "failed",
            "error": "No successful MCP web search returned an official Databricks URL",
            "answer": answer,
        }
    answer_urls = databricks_urls(answer)
    search = next((call for call in searches if answer_urls & found[call["id"]]), None)
    if search is None:
        return {
            "status": "failed",
            "error": "Completed answer does not repeat a Databricks URL from the search",
            "answer": answer,
        }
    shared = sorted(answer_urls & found[search["id"]])
    return {
        "status": "passed",
        "answer": answer,
        "mcpToolId": search["id"],
        "mcpToolName": search["name"],
        "url": shared[0],
    }


def matches_task_prompt(records, task):
    return any(
        isinstance(record, dict)
        and isinstance(message := record.get("message"), dict)
        and message.get("role") == "user"
        and task["prompt"] in content_text(message.get("content", []))
        for record in records
    )


def evaluate(records, task):
    paths = posixpath if task.get("platform") == "macos" else ntpath
    messages = [
        record["message"]
        for record in records
        if isinstance(record, dict) and isinstance(record.get("message"), dict)
    ]
    if not matches_task_prompt(records, task):
        return {"status": "pending"}
    answers = [
        content_text(message.get("content", []))
        for message in messages
        if message.get("role") == "assistant" and message.get("stop_reason") == "end_turn"
    ]
    answers = [answer for answer in answers if answer.strip()]
    if not answers:
        return {"status": "pending"}
    answer = answers[-1].strip()
    blocks = [block for message in messages for block in content_blocks(message.get("content"))]
    results = {
        block["tool_use_id"]: block
        for block in blocks
        if block.get("type") == "tool_result"
        and isinstance(block.get("tool_use_id"), str)
        and block["tool_use_id"]
    }
    calls = [
        block
        for block in blocks
        if block.get("type") == "tool_use"
        and isinstance(block.get("id"), str)
        and block["id"] in results
        and isinstance(block.get("input"), dict)
        and not results[block["id"]].get("is_error")
    ]
    if task["capability"] == "mcp":
        return evaluate_mcp(answer, calls, results, task, blocks, records)
    if answer != task["expected"]:
        return {
            "status": "failed",
            "error": "Completed answer does not match the file",
            "answer": answer,
        }
    read = next(
        (
            call
            for call in calls
            if call.get("name") == "Read"
            and isinstance(call["input"].get("file_path"), str)
            and paths.normcase(paths.normpath(call["input"]["file_path"]))
            == paths.normcase(paths.normpath(task["expectedFile"]))
            and task["expected"] in content_text(results[call["id"]].get("content", []))
        ),
        None,
    )
    if read is None:
        return {"status": "failed", "error": "No successful Read of the expected file and contents"}
    skill = next(
        (
            call
            for call in calls
            if call.get("name") == "Skill" and call["input"].get("skill") == task.get("skill")
        ),
        None,
    )
    if task["capability"] == "skill" and skill is None:
        return {"status": "failed", "error": "No successful invocation of the expected skill"}
    return {
        "status": "passed",
        "answer": answer,
        "file": read["input"]["file_path"],
        "readToolId": read["id"],
        "skillToolId": skill["id"] if skill else None,
    }


SYNTHETIC_MODEL = "<synthetic>"


def api_error(row):
    """Describe a failed inference call that Claude Code recorded in a transcript row.

    Claude Code stores a failed request as a synthetic assistant message flagged
    `isApiErrorMessage`, with text starting "API Error" and, when known, `apiErrorStatus`.
    """
    message = row.get("message") if isinstance(row.get("message"), dict) else {}
    if message.get("role") != "assistant" and row.get("type") != "assistant":
        return None
    text = content_text(message.get("content")).strip()
    flagged = (
        row.get("isApiErrorMessage") is True
        or row.get("apiErrorStatus") is not None
        or (message.get("model") == SYNTHETIC_MODEL and text.startswith("API Error"))
    )
    if not flagged:
        return None
    status = row.get("apiErrorStatus")
    return f"HTTP {status}: {text}" if status is not None else text or "unknown API error"


def first_api_error(rows):
    return next(
        (error for row in rows if isinstance(row, dict) and (error := api_error(row))), None
    )


def completed_reply(messages):
    """Return whether a transcript has a finished, non-empty reply from a real model."""
    return any(
        message.get("role") == "assistant"
        and message.get("stop_reason") == "end_turn"
        and message.get("model")
        and message["model"] != SYNTHETIC_MODEL
        and content_text(message.get("content")).strip()
        for message in messages
    )


def evaluate_routing(records, children, decisions, task):
    # Only inference success and routing structure are asserted; reply wording, and whether the
    # parent or child chose to Read the file, are model behavior and are deliberately unchecked.
    if error := first_api_error(records):
        return {"status": "failed", "error": f"Parent inference call failed: {error}"}
    for agent_id, rows in children.items():
        if error := first_api_error(rows):
            return {
                "status": "failed",
                "error": f"Child {agent_id} inference call failed: {error}",
            }
    messages = [row["message"] for row in records if isinstance(row.get("message"), dict)]
    if not completed_reply(messages):
        return {"status": "pending"}
    failure = {"status": "failed"}
    models = {
        message["model"]
        for message in messages
        if message.get("role") == "assistant"
        and message.get("model")
        and message["model"] != SYNTHETIC_MODEL
    }
    if models != {task["parentModel"]}:
        return {**failure, "error": "Parent model changed during subagent routing"}
    calls = {
        block["id"]: block
        for message in messages
        for block in content_blocks(message.get("content"))
        if block.get("type") == "tool_use" and block.get("name") in {"Agent", "Task"}
    }
    delegation_results = {
        block["tool_use_id"]: block
        for message in messages
        for block in content_blocks(message.get("content"))
        if block.get("type") == "tool_result" and block.get("tool_use_id") in calls
    }
    receipts = {
        block["tool_use_id"]: row["toolUseResult"]
        for row in records
        if isinstance(row.get("toolUseResult"), dict)
        for block in content_blocks(row.get("message", {}).get("content"))
        if block.get("tool_use_id") in calls
    }
    incomplete = {
        tool_id
        for tool_id, result in delegation_results.items()
        if result.get("is_error")
        or (
            isinstance(status := receipts.get(tool_id, {}).get("status"), str)
            and status
            and status != "completed"
        )
    }
    completed = {
        tool_id: receipt
        for tool_id, receipt in receipts.items()
        if receipt.get("status") == "completed" and tool_id not in incomplete
    }
    if not completed:
        return {**failure, "error": "No completed native delegation receipt"}
    if task["routingEnabled"] and not decisions:
        return {**failure, "error": "No real Smart Router decision for the native session"}
    if not task["routingEnabled"] and decisions:
        return {**failure, "error": "Disabled routing produced a classifier decision"}
    if not task["routingEnabled"]:
        for tool_id, call in calls.items():
            agent_types = (
                receipts.get(tool_id, {}).get("agentType", ""),
                call.get("input", {}).get("subagent_type", ""),
            )
            if any(str(name).startswith("ug:") for name in agent_types):
                return {**failure, "error": "Disabled routing still selected a UG routing role"}
    completed_decisions = []
    for decision in decisions:
        tool_id = decision.get("tool_use_id")
        if tool_id not in calls or decision.get("selected_model") not in task["candidates"]:
            return {**failure, "error": "Routing decision does not match a completed offered route"}
        call_prompt = calls[tool_id].get("input", {}).get("prompt", "")
        digest = hashlib.sha256(call_prompt.encode()).hexdigest()
        if decision.get("prompt", {}).get("sha256") != digest:
            return {**failure, "error": "Classifier assignment differs from native delegation"}
        if tool_id in incomplete:
            continue
        if tool_id not in completed:
            return {
                **failure,
                "error": "Routing decision has no completed or failed native outcome",
            }
        receipt = completed[tool_id]
        if receipt.get("resolvedModel") != decision["selected_model"]:
            return {**failure, "error": "Native child silently used a different model"}
        completed_decisions.append(decision)
    routed_tools = {decision["tool_use_id"] for decision in completed_decisions}
    if task["routingEnabled"] and not routed_tools:
        return {**failure, "error": "No routed delegation completed"}
    child_models = []
    for tool_id, receipt in completed.items():
        rows = children.get(receipt.get("agentId"), [])
        if not rows:
            return {**failure, "error": "Missing native child transcript"}
        expected_model = next(
            (d["selected_model"] for d in completed_decisions if d.get("tool_use_id") == tool_id),
            receipt.get("resolvedModel"),
        )
        assistant = [
            row["message"]
            for row in rows
            if row.get("message", {}).get("role") == "assistant"
            and row["message"].get("model")
            and row["message"]["model"] != SYNTHETIC_MODEL
        ]
        if not assistant or any(message.get("model") != expected_model for message in assistant):
            return {**failure, "error": "Child transcript differs from resolved model"}
        if not completed_reply(assistant):
            return {**failure, "error": "Child has no completed non-empty assistant reply"}
        child_models.append(expected_model)
    return {
        "status": "passed",
        "parentModels": sorted(models),
        "childModels": child_models,
        "routingDecisions": completed_decisions,
        "incompleteDelegations": sorted(incomplete),
    }


def read_records(path):
    records = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            records.append(row)
    return records


def inspect_sessions(root, task):
    started = datetime.fromisoformat(task["startedAfter"]).timestamp()
    paths = []
    for path in root.glob("**/projects/session/*.jsonl"):
        try:
            modified = path.stat().st_mtime
        except FileNotFoundError:
            continue
        if modified >= started:
            paths.append((modified, path))
    pending = {"status": "pending"}
    for _, path in sorted(paths, reverse=True):
        try:
            records = read_records(path)
        except FileNotFoundError:
            continue
        if task.get("sessionId") and path.stem != task["sessionId"]:
            continue
        if anchor := task.get("afterParentUuid"):
            index = next((i for i, row in enumerate(records) if row.get("uuid") == anchor), None)
            if index is None:
                return {
                    "status": "failed",
                    "error": "Follow-up transcript checkpoint is missing",
                    "transcript": str(path),
                }
            records = records[index + 1 :]
        if task["capability"] == "routing" and matches_task_prompt(records, task):
            children = {}
            child_paths = []
            for child_path in (path.parent / path.stem).glob("subagents/*.jsonl"):
                try:
                    child = read_records(child_path)
                except FileNotFoundError:
                    continue
                for row in child:
                    if row.get("agentId"):
                        children[row["agentId"]] = child
                        child_paths.append(str(child_path))
                        break
            log = Path(task["routerLogDirectory"]) / f"cowork-{path.stem}.jsonl"
            history = read_records(log) if log.exists() else []
            history = history[task.get("routingHistoryOffset", 0) :]
            decisions = [row for row in history if row.get("type") == "decision"]
            result = evaluate_routing(records, children, decisions, task)
            result["childTranscripts"] = child_paths
            result["routingHistory"] = history
        else:
            result = evaluate(records, task)
        if result["status"] != "pending":
            return {**result, "transcript": str(path)}
        if "transcript" not in pending and matches_task_prompt(records, task):
            pending = {**result, "transcript": str(path)}
    return pending


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--sessions-root", type=Path, required=True)
    args = parser.parse_args()
    task = json.loads(args.task.read_text(encoding="utf-8-sig"))
    print(json.dumps(inspect_sessions(args.sessions_root, task)))
