"""Give each native Cowork test one retry after its normal cleanup."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process


def run_with_retry(run, evidence, report_name="result.json"):
    for attempt in (1, 2):
        status = run(attempt)
        if status == 0 or attempt == 2:
            return status
        report_path = evidence / report_name
        if not report_path.exists():
            return status
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
        if any(
            report.get(key)
            for key in ("cleanupError", "policyRestoreError", "logError", "setupError")
        ):
            return status
        archive = evidence / "attempt-1"
        archive.mkdir()
        for path in evidence.iterdir():
            if path == archive:
                continue
            if path.name == "configuration.json":
                shutil.copy2(path, archive / path.name)
            else:
                shutil.move(str(path), archive / path.name)
        print("Cowork test failed; retrying once (first evidence: attempt-1)", flush=True)
    raise AssertionError("unreachable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--report", default="result.json")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("a native test command is required")
    return run_with_retry(
        lambda attempt: (
            process.run(
                command,
                stdin=subprocess.DEVNULL,
                check=False,
                env={**os.environ, "UG_COWORK_ATTEMPT": str(attempt)},
            ).returncode
        ),
        args.evidence,
        args.report,
    )


if __name__ == "__main__":
    raise SystemExit(main())
