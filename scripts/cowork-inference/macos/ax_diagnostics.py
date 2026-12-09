"""Record fixed Accessibility metadata without retaining UI text."""

import json
import os
import platform
import re
from datetime import UTC, datetime

COUNT_FIELDS = ("windows", "nodes", "sheets", "textAreas", "appPid")


def ci_identifier(name, pattern):
    value = os.environ.get(name, "")
    return value if re.fullmatch(pattern, value) else None


def record_prompt_failure(output, evidence):
    event = {
        "event": "prompt_control_unavailable",
        "at": datetime.now(UTC).isoformat(),
        "operation": "type",
        "capability": evidence.name
        if evidence.name in {"file", "skill", "mcp", "routing-on", "routing-off"}
        else "inference"
        if evidence.name == "macos-cowork-evidence"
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
        root = evidence if evidence.name == "macos-cowork-evidence" else evidence.parent
        with (root / "version.txt").open(encoding="utf-8") as version_file:
            version = version_file.read(128).strip()
        event["desktopVersion"] = version if re.fullmatch(r"\d+(?:\.\d+){1,3}", version) else None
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
        if type(data.get("newTaskTitleSeen")) is not bool:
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
        event.update(counts, newTaskTitleSeen=data["newTaskTitleSeen"], **statuses)
        event["captureStatus"] = "available"
    except (TypeError, ValueError, RecursionError):
        pass
    try:
        path = evidence / "prompt-ax-failures.jsonl"
        if not path.exists() or path.stat().st_size < 16_384:
            with path.open("a", encoding="utf-8") as result:
                result.write(json.dumps(event) + "\n")
    except OSError:
        pass
