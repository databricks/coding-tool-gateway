import json
import os
import platform
import re
from datetime import UTC, datetime
from pathlib import Path


class ProbeStopped(TimeoutError):
    pass


def process_group_members(snapshot, group):
    members = []
    count = 0
    unparsed_rows = 0
    for line in snapshot.splitlines():
        try:
            pid, ppid, pgid, uid, ruid, state, command = line.split(maxsplit=6)
            pid, ppid, pgid, uid, ruid = map(int, (pid, ppid, pgid, uid, ruid))
        except ValueError:
            unparsed_rows += 1
            continue
        if pgid != group:
            continue
        count += 1
        if len(members) == 32:
            continue
        executable = Path(command).name
        members.append(
            {
                "pid": pid,
                "ppid": ppid,
                "pgid": pgid,
                "uid": uid,
                "ruid": ruid,
                "state": state if re.fullmatch(r"[A-Za-z+<>-]{1,16}", state) else "unknown",
                # Arbitrary executable names can contain user data; retain only known helpers.
                "executable": executable
                if executable
                in {"screencapture", "Claude", "Python", "python3", "osascript", "swift"}
                else "other",
            }
        )
    return {"members": members, "member_count": count, "unparsed_rows": unparsed_rows}


def redact(text):
    for key in (
        "DATABRICKS_BEARER",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "DATABRICKS_CLIENT_SECRET",
        "UG_COWORK_PAT",
    ):
        secret = os.environ.get(key)
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"\bsk-ant-[A-Za-z0-9_-]+", "[REDACTED]", text)
    text = re.sub(r"\bdapi[0-9a-f]{32}(-\d+)?\b", "[REDACTED]", text)
    text = re.sub(r"(?i)\bBearer\s+[^\s\"'<>]+", "Bearer [REDACTED]", text)
    return re.sub(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[REDACTED]", text)


COUNT_FIELDS = ("windows", "nodes", "sheets", "textAreas", "appPid")


def ci_identifier(name, pattern):
    value = os.environ.get(name, "")
    return value if re.fullmatch(pattern, value) else None


def record_prompt_failure(output, evidence, base_evidence, capability):
    event = {
        "event": "prompt_control_unavailable",
        "at": datetime.now(UTC).isoformat(),
        "operation": "type",
        "capability": capability
        if capability in {"inference", "file", "skill", "mcp", "routing-on", "routing-off"}
        else None,
        "runId": ci_identifier("GITHUB_RUN_ID", r"\d{1,32}"),
        "runAttempt": ci_identifier("GITHUB_RUN_ATTEMPT", r"\d{1,8}"),
        "job": ci_identifier("GITHUB_JOB", r"[A-Za-z0-9_-]{1,100}"),
        "commit": ci_identifier("GITHUB_SHA", r"[0-9a-f]{40}"),
        "jobUrl": None,
        "sessionId": None,
        "traceId": None,
        "pythonVersion": platform.python_version(),
        "captureStatus": "unavailable",
    }
    try:
        with (base_evidence / "version.txt").open(encoding="utf-8") as version_file:
            version = version_file.read(128).strip()
        event["desktopVersion"] = version if re.fullmatch(r"\d+(?:\.\d+){1,3}", version) else None
    except ProbeStopped:
        raise
    except (OSError, UnicodeError):
        event["desktopVersion"] = None
    try:
        if len(output) > 8192:
            raise ValueError("diagnostic too large")
        data = json.loads(output)
        if not isinstance(data, dict):
            raise ValueError("diagnostic is not an object")
        counts = {name: data.get(name) for name in COUNT_FIELDS}
        if any(type(value) is not int or not 0 <= value <= 1_000_000 for value in counts.values()):
            raise ValueError("invalid count")
        if type(data.get("activeNewTaskTitleSeen")) is not bool:
            raise ValueError("invalid title flag")
        statuses = {name: data.get(name) for name in ("childStatuses", "descriptionStatuses")}
        for values in statuses.values():
            if not isinstance(values, dict) or len(values) > 32:
                raise ValueError("invalid status counts")
            if any(
                not isinstance(key, str)
                or not re.fullmatch(r"-?\d{1,6}", key)
                or type(value) is not int
                or not 0 <= value <= 1_000_000
                for key, value in values.items()
            ):
                raise ValueError("invalid status count")
        event.update(counts, activeNewTaskTitleSeen=data["activeNewTaskTitleSeen"], **statuses)
        event["captureStatus"] = "available"
    except (TypeError, ValueError, RecursionError):
        pass
    try:
        path = evidence / "prompt-ax-failures.jsonl"
        if not path.exists() or path.stat().st_size < 16_384:
            with path.open("a", encoding="utf-8") as result:
                result.write(json.dumps(event) + "\n")
    except ProbeStopped:
        raise
    except OSError:
        pass
