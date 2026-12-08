import os
import re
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
