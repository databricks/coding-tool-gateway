"""Require a complete native Cowork journey without hiding recovered startups."""

import argparse
import json
import re
import runpy
from pathlib import Path

PHASE_REPORTS = {
    "inference": "result.json",
    "file": "file/result.json",
    "skill": "skill/result.json",
    "routing-on": "routing-on/result.json",
    "routing-off": "routing-off/result.json",
    "mcp": "mcp/result.json",
}
STARTUP_JOURNEYS = {"inference-file", "skill-routing-on", "routing-off"}
TERMINAL_CAPABILITIES = {"inference-file", "skill-routing-on", "routing-off", "mcp"}
OUTCOMES = {"success", "failure", "unknown"}
MAX_REPORT_BYTES = 1024 * 1024
STARTUP_CONTRACT = runpy.run_path(
    str(Path(__file__).parent / "cowork-inference/macos/startup_contract.py")
)
valid_startup_record = STARTUP_CONTRACT["valid_startup_record"]


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def read_report(path):
    with path.open("rb") as source:
        content = source.read(MAX_REPORT_BYTES + 1)
    if len(content) > MAX_REPORT_BYTES:
        raise ValueError("report exceeds size limit")
    value = json.loads(content, object_pairs_hook=unique_object)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def startup_record(value):
    if not valid_startup_record(value):
        raise ValueError("unsupported startup schema")
    journey = value.get("journeyId")
    if not isinstance(journey, str) or journey not in STARTUP_JOURNEYS:
        raise ValueError("unexpected startup journey")
    first, final = value.get("firstStartupOutcome"), value.get("finalStartupOutcome")
    reason = value["firstFailureReason"]
    if (
        not isinstance(first, str)
        or not isinstance(final, str)
        or first not in OUTCOMES
        or final not in OUTCOMES
    ):
        raise ValueError("invalid startup outcome")
    return {
        "schemaVersion": value["schemaVersion"],
        "journeyId": journey,
        "firstStartupOutcome": first,
        "firstFailureReason": reason,
        "finalStartupOutcome": final,
        "startupAttemptCount": value["startupAttemptCount"],
        "recovered": value["recovered"],
        "complete": value["complete"],
    }


def summarize(evidence, *, sample, source_sha, run_id, native_outcome):
    errors = []
    phases = {}
    for phase, filename in PHASE_REPORTS.items():
        try:
            report = read_report(evidence / filename)
            passed = report.get("responseAsserted") is True
            if phase != "inference":
                passed = passed and report.get("passed") is True
            phases[phase] = passed
            if not passed:
                errors.append(f"{phase}: native phase did not pass")
        except (OSError, ValueError, RecursionError):
            phases[phase] = False
            errors.append(f"{phase}: missing or invalid native result")
    wrappers = {}
    for capability in sorted(TERMINAL_CAPABILITIES):
        try:
            report = read_report(evidence / f"terminal-outcome-{capability}.json")
            wrappers[capability] = (
                type(report.get("schemaVersion")) is int
                and report["schemaVersion"] == 1
                and report.get("capability") == capability
                and report.get("complete") is True
                and report.get("passed") is True
            )
        except (OSError, ValueError, RecursionError):
            wrappers[capability] = False
        if not wrappers[capability]:
            errors.append(f"{capability}: Terminal wrapper did not finish successfully")
    try:
        if (evidence / "version.txt").read_text().strip() != "4.23118.0":
            errors.append("Desktop version differs from the study pin")
    except (OSError, UnicodeError):
        errors.append("Desktop version evidence is unavailable")
    journeys = {}
    try:
        recovery = read_report(evidence / "startup-recovery.json")
        records = recovery.get("journeys")
        if (
            type(recovery.get("schemaVersion")) is not int
            or recovery["schemaVersion"] != 1
            or not isinstance(records, list)
        ):
            raise ValueError("unsupported recovery envelope")
        if len(records) > 12:
            raise ValueError("too many startup records")
        for raw in records:
            record = startup_record(raw)
            key = record["journeyId"]
            if key in journeys and journeys[key] != record:
                raise ValueError("conflicting startup records")
            journeys[key] = record
    except (OSError, ValueError, RecursionError):
        journeys = {}
        errors.append("startup recovery evidence is missing, invalid or contradictory")
    missing = sorted(STARTUP_JOURNEYS - journeys.keys())
    if missing:
        errors.append("required startup journeys are missing")
    for journey, record in journeys.items():
        if not record["complete"] or record["finalStartupOutcome"] != "success":
            errors.append(f"{journey}: startup did not finish successfully")
    if native_outcome != "success":
        errors.append("native workflow did not succeed")
    records = list(journeys.values())
    return {
        "schemaVersion": 1,
        "sample": sample,
        "sourceSha": source_sha,
        "runId": run_id,
        "nativeOutcome": native_outcome,
        "passed": not errors,
        "phaseResults": phases,
        "wrapperResults": wrappers,
        "startupJourneys": records,
        "missingStartupJourneys": missing,
        "firstAttemptStartupFailures": sum(r["firstStartupOutcome"] == "failure" for r in records),
        "nativeTimeoutFirstAttempts": sum(
            r["firstFailureReason"] == "native_vm_connection_timeout" for r in records
        ),
        "recoveredStartups": sum(r["recovered"] for r in records),
        "finalStartupFailures": sum(r["finalStartupOutcome"] == "failure" for r in records),
        "incompleteStartups": sum(not r["complete"] for r in records),
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--sample", type=int, required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--native-outcome", choices=("success", "failure", "cancelled", "skipped"), required=True
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.sample < 1000 or not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
        parser.error("invalid study sample or source identity")
    if not re.fullmatch(r"[0-9]{1,20}", args.run_id):
        parser.error("invalid workflow run identity")
    result = summarize(
        args.evidence,
        sample=args.sample,
        source_sha=args.source_sha,
        run_id=args.run_id,
        native_outcome=args.native_outcome,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"Cowork study sample {args.sample}: passed={result['passed']}, "
        f"firstStartupFailures={result['firstAttemptStartupFailures']}, "
        f"recovered={result['recoveredStartups']}, finalStartupFailures={result['finalStartupFailures']}"
    )
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
