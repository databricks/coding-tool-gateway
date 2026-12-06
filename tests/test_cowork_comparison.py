import json
import runpy

import pytest

validate = runpy.run_path("scripts/cowork-inference/validate-comparison.py")["validate"]


def evidence(tmp_path, second_start="00:02:00", second_stop="00:03:05"):
    events = [
        {"event": "startup_complete", "at": "2026-12-06 00:00:10"},
        {"event": "shutdown_started", "at": "2026-12-06 00:00:20"},
        {"event": "startup_complete", "at": f"2026-12-06 {second_start}"},
        {"event": "shutdown_started", "at": f"2026-12-06 {second_stop}"},
    ]
    (tmp_path / "routing-on").mkdir()
    (tmp_path / "comparison-vm-timeline.json").write_text(
        json.dumps({"status": "available", "events": events})
    )

    def phase(event, at):
        return {
            "startupState": "ready",
            "appExitCode": None,
            "at": at,
            "timeline": {"status": "available", "events": [event]},
        }

    first = {
        "responseAsserted": True,
        "exitCode": 0,
        "vmStartupPhases": {
            "startup-before-stop": phase(events[0], "2026-12-06T00:00:11+00:00"),
            "startup-before-stop-recheck": phase(events[0], "2026-12-06T00:00:19+00:00"),
        },
    }
    second = {
        "responseAsserted": True,
        "exitCode": 0,
        "vmStartupPhases": {
            "startup-after-routing-task": phase(events[2], f"2026-12-06T{second_start}+00:00")
        },
    }
    (tmp_path / "result.json").write_text(json.dumps(first))
    (tmp_path / "routing-on/result.json").write_text(json.dumps(second))
    return events


def test_complete_lifetimes_and_observation_window(tmp_path):
    evidence(tmp_path)
    assert validate(tmp_path) == {
        "startupToShutdownSeconds": [10, 65],
        "secondStartupObservedFor60Seconds": True,
    }


def test_short_observation_is_not_reported_as_full_window(tmp_path):
    evidence(tmp_path, second_stop="00:02:20")
    assert validate(tmp_path)["secondStartupObservedFor60Seconds"] is False


def test_timeout_or_shutdown_before_startup_fails(tmp_path):
    events = evidence(tmp_path)
    events.insert(2, {"event": "guest_vsock_timeout", "at": "2026-12-06 00:01:00"})
    (tmp_path / "comparison-vm-timeline.json").write_text(
        json.dumps({"status": "available", "events": events})
    )
    with pytest.raises(ValueError, match="VM startup failure"):
        validate(tmp_path)
    del events[2:4]
    (tmp_path / "comparison-vm-timeline.json").write_text(
        json.dumps({"status": "available", "events": events})
    )
    with pytest.raises(ValueError, match="shut down before full startup"):
        validate(tmp_path)
