import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path


def validate(evidence):
    def read(path):
        return json.loads((evidence / path).read_text())

    timeline = read("comparison-vm-timeline.json")
    if timeline["status"] != "available" or timeline.get("truncated"):
        raise ValueError("VM timeline is incomplete")
    events = timeline["events"]
    failures = {"guest_vsock_timeout", "startup_failed", "auto_reinstall"}
    if any(event["event"] in failures for event in events):
        raise ValueError("VM startup failure observed")
    segments = []
    segment = []
    for event in events:
        segment.append(event)
        if event["event"] == "shutdown_started":
            segments.append(segment)
            segment = []
    if len(segments) != 2 or any(event["event"] == "startup_complete" for event in segment):
        raise ValueError("Expected exactly two complete Desktop lifetimes")
    durations = []
    for segment in segments:
        startups = [event for event in segment if event["event"] == "startup_complete"]
        if not startups:
            raise ValueError("Desktop shut down before full startup")
        durations.append(
            (
                datetime.fromisoformat(segment[-1]["at"])
                - datetime.fromisoformat(startups[-1]["at"])
            ).total_seconds()
        )
        if durations[-1] < 0:
            raise ValueError("VM event timestamps are out of order")
    first = read("result.json")
    second = read("routing-on/result.json")
    for result in (first, second):
        if not result.get("responseAsserted") or result.get("exitCode") != 0:
            raise ValueError("Task or Desktop cleanup did not succeed")
        if any(
            result.get(key)
            for key in (
                "error",
                "cleanupError",
                "captureError",
                "vmStartupCleanupError",
                "vmStartupRecheckError",
            )
        ):
            raise ValueError("Task or evidence reported an error")
    for result, phase in (
        (first, "startup-before-stop"),
        (first, "startup-before-stop-recheck"),
        (second, "startup-after-routing-task"),
    ):
        observation = result.get("vmStartupPhases", {}).get(phase, {})
        if observation.get("startupState") != "ready" or observation.get("appExitCode") is not None:
            raise ValueError(f"Missing live current-launch startup gate: {phase}")
        current = observation.get("timeline", {})
        if current.get("status") != "available" or current.get("truncated"):
            raise ValueError(f"Incomplete current-launch timeline: {phase}")
        index = 0 if result is first else 1
        startup = next(event for event in segments[index] if event["event"] == "startup_complete")
        if startup not in current.get("events", []):
            raise ValueError(f"Gate does not match the observed Desktop lifetime: {phase}")
        at = datetime.fromisoformat(observation["at"]).astimezone(UTC).replace(tzinfo=None)
        start = datetime.fromisoformat(startup["at"])
        shutdown = datetime.fromisoformat(segments[index][-1]["at"])
        if not start <= at < shutdown + timedelta(seconds=1):
            raise ValueError(f"Gate falls outside its Desktop lifetime: {phase}")
    return {
        "startupToShutdownSeconds": durations,
        "secondStartupObservedFor60Seconds": durations[1] >= 60,
    }


if __name__ == "__main__":
    result = validate(Path(sys.argv[1]))
    print(json.dumps(result, indent=2))
    (Path(sys.argv[1]) / "comparison-validation.json").write_text(json.dumps(result, indent=2))
