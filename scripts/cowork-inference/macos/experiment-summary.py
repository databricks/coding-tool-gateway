"""Summarize native evidence without copying prompts, transcripts, or credentials."""

import json
import os
import sys
from datetime import datetime
from pathlib import Path


def summarize(root, include_mcp=False, file_only=False, expected_cpu_count=None):
    phases = {}
    names = (
        "file",
        "skill",
        "routing-on",
        "routing-on/session-off",
        "routing-on/session-on",
        "routing-off",
    )
    if file_only:
        names = ("file",)
    for name in (*names, "mcp") if include_mcp else names:
        path = root / name / "result.json"
        if not path.exists():
            phases[name] = {"status": "not_run"}
            continue
        report = json.loads(path.read_text())
        session = report.get("session", {})
        phases[name] = {
            "status": "passed" if report.get("passed") else "failed",
            "taskPassed": report.get("taskPassed", session.get("status") == "passed"),
            "failurePhase": report.get("failurePhase"),
            "routingDisplayVerified": report.get("routingDisplayVerified"),
            "logsDisplayVerified": report.get("logsDisplayVerified"),
            "parentModels": session.get("parentModels", []),
            "childModels": session.get("childModels", []),
            "exitCode": report.get("exitCode"),
            "vmStartup": {},
        }
        for phase, observation in report.get("vmStartupPhases", {}).items():
            events = observation.get("timeline", {}).get("events", [])
            times = {}
            for event in events:
                if event["event"] in {
                    "vm_boot_completed",
                    "guest_vsock_connect_completed",
                    "guest_ready_completed",
                    "guest_vsock_timeout",
                    "startup_complete",
                }:
                    times.setdefault(event["event"], datetime.fromisoformat(event["at"]))
            boot = times.get("vm_boot_completed")
            phases[name]["vmStartup"][phase] = {
                "startupState": observation.get("startupState"),
                "passed": observation.get("passed", observation.get("startupState") == "ready"),
                "secondsAfterBoot": {
                    event: (at - boot).total_seconds() for event, at in times.items() if boot
                },
            }
    allocations = {}
    if expected_cpu_count is not None:
        native_names = ("", "file", "skill", "routing-on", "routing-off")
        if include_mcp:
            native_names = (*native_names, "mcp")
        for name in native_names:
            path = root / name / "result.json"
            report = json.loads(path.read_text()) if path.exists() else {}
            allocation = report.get("vmResourceAllocation", {})
            allocations[name or "cold-inference"] = {
                "passed": allocation.get("passed") is True
                and set(allocation.get("cpuCounts", [])) == {expected_cpu_count}
                and set(allocation.get("memoryGB", [])) == {4},
                "cpuCounts": allocation.get("cpuCounts", []),
                "memoryGB": allocation.get("memoryGB", []),
                "error": report.get("vmResourceAllocationError"),
            }
    return {
        "diagnosticOnly": file_only,
        "testedSha": (root / "tested-sha.txt").read_text().strip()
        if (root / "tested-sha.txt").exists()
        else None,
        "experiment": (root / "experiment.txt").read_text().strip()
        if (root / "experiment.txt").exists()
        else None,
        "allPhasesPassed": all(phase["status"] == "passed" for phase in phases.values())
        and all(allocation["passed"] for allocation in allocations.values()),
        "vmResourceAllocations": allocations,
        "phases": phases,
    }


if __name__ == "__main__":
    evidence = Path(sys.argv[1])
    evidence.mkdir(parents=True, exist_ok=True)
    result = summarize(
        evidence,
        include_mcp=os.environ.get("INCLUDE_MCP") == "true",
        file_only=os.environ.get("FILE_ONLY") == "true",
        expected_cpu_count=int(os.environ["EXPECTED_VM_CPU_COUNT"])
        if os.environ.get("EXPECTED_VM_CPU_COUNT")
        else None,
    )
    rendered = json.dumps(result, indent=2)
    (evidence / "experiment-summary.json").write_text(rendered + "\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as output:
            output.write(f"```json\n{rendered}\n```\n")
    if not result["allPhasesPassed"]:
        raise SystemExit("Native comparison has failed or unexecuted phases; see evidence")
