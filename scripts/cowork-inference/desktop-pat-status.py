"""Report the sanitized advisory status for a Cowork Desktop PAT cleanup."""

import json
import os
import sys
from pathlib import Path

STATUS_REASONS = {
    "confirmed": {None},
    "unconfirmed": {"attempt_interrupted", "cleanup_failed"},
    "no-record": {"token_id_record_missing"},
}


def _object_without_duplicate_keys(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError("duplicate JSON key")
        record[key] = value
    return record


def read_status(path, status_saved):
    if status_saved != "true":
        return "unknown"

    try:
        record = json.loads(
            path.read_text(encoding="utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (OSError, UnicodeError, ValueError):
        return "unknown"

    if not isinstance(record, dict) or set(record) != {"schemaVersion", "status", "reason"}:
        return "unknown"
    if type(record["schemaVersion"]) is not int or record["schemaVersion"] != 1:
        return "unknown"
    status = record["status"]
    reason = record["reason"]
    if not isinstance(status, str) or status not in STATUS_REASONS:
        return "unknown"
    if reason is not None and not isinstance(reason, str):
        return "unknown"
    if reason not in STATUS_REASONS[status]:
        return "unknown"
    return status


def summary(status):
    if status == "confirmed":
        return "Revocation was confirmed."
    if status == "unconfirmed":
        return "Revocation could not be confirmed; the token may remain active."
    if status == "no-record":
        return "No token ID record was available; whether a token exists is unknown."
    return "Cleanup status is missing or invalid; revocation state is unknown."


def main():
    status = read_status(Path(sys.argv[1]), sys.argv[2]) if len(sys.argv) == 3 else "unknown"
    detail = summary(status)
    message = f"### Desktop PAT cleanup advisory\n\n- Status: **{status}**\n- {detail}\n"
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with Path(summary_path).open("a", encoding="utf-8") as output:
                output.write(message)
        except OSError:
            status = "unknown"
            detail = "Cleanup status could not be added to the job summary."

    print(f"Desktop PAT cleanup advisory: {status}. {detail}")
    if status != "confirmed":
        print("::warning::Desktop PAT cleanup is not confirmed; inspect the advisory summary.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
