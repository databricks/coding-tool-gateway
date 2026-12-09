import importlib.util
import json
import runpy
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/cowork-inference/macos"
GuestBootObserver = runpy.run_path(str(SCRIPTS / "guest_boot.py"))["GuestBootObserver"]


def test_guest_boot_observer_retains_only_new_milestones_after_log_removal(tmp_path):
    log = tmp_path / "coworkd.log"
    log.write_bytes(b"[KERNEL] Run /init as init process old-secret\n")
    output = tmp_path / "evidence" / "guest-boot.json"
    observer = GuestBootObserver(log, output, "routing-off")
    observer.observe()
    assert json.loads(output.read_text())["events"] == {}

    with log.open("ab") as stream:
        stream.write(
            b"[KERNEL] Run /init as init process private-prompt\n"
            b"NET: Registered PF_VSOCK protocol family\n"
            b"[coworkd] starting coworkd private-token\n"
        )
    observer.observe()
    log.unlink()
    observer.observe()

    text = output.read_text()
    result = json.loads(text)
    assert result["status"] == "missing"
    assert set(result["events"]) == {
        "kernel_output",
        "init_started",
        "vsock_registered",
        "coworkd_started",
    }
    assert result["scope"] == "after_terminal_checkpoint"
    assert "private" not in text and "old-secret" not in text


def test_guest_boot_observer_handles_split_markers_and_log_rotation(tmp_path):
    log = tmp_path / "coworkd.log"
    log.write_bytes(b"previous launch " * 100)
    output = tmp_path / "guest-boot.json"
    observer = GuestBootObserver(log, output, "routing-off")
    with log.open("ab") as stream:
        stream.write(b"[KER")
    observer.observe()
    with log.open("ab") as stream:
        stream.write(b"NEL] Run /init as init process\n")
    observer.observe()
    assert set(observer.events) == {"kernel_output", "init_started"}

    # A rename-style rotation keeps a file at least as long as the old offset, so only the
    # inode change shows it is a new log.
    previous_size = log.stat().st_size
    log.rename(log.with_name("coworkd.log.1"))
    log.write_bytes(b"[KERNEL] Kernel panic\n".ljust(previous_size + 1, b" "))
    observer.observe()
    assert set(observer.events) == {"kernel_output", "init_started", "kernel_panic"}


def test_guest_boot_observer_drains_output_larger_than_one_read(tmp_path):
    log = tmp_path / "coworkd.log"
    output = tmp_path / "guest-boot.json"
    observer = GuestBootObserver(log, output, "routing-off")
    log.write_bytes(b"x" * (3 * 65_536) + b"[coworkd] starting coworkd\n")
    observer.observe()
    assert "coworkd_started" in observer.events
    assert json.loads(output.read_text())["behind"] is False


def test_guest_boot_observer_accepts_new_file_and_survives_evidence_write_failure(tmp_path):
    log = tmp_path / "coworkd.log"
    output = tmp_path / "not-a-directory" / "guest-boot.json"
    output.parent.write_text("file")
    observer = GuestBootObserver(log, output, "routing-off")
    log.write_bytes(b"[KERNEL] Kernel panic\n")
    observer.observe()
    assert set(observer.events) == {"kernel_output", "kernel_panic"}


def test_guest_boot_observer_samples_during_a_controlled_failure(tmp_path):
    log = tmp_path / "coworkd.log"
    output = tmp_path / "guest-boot.json"
    observer = GuestBootObserver(log, output, "routing-off")
    observer.start()
    try:
        log.write_bytes(b"[KERNEL] Kernel panic\n")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if "kernel_panic" in json.loads(output.read_text())["events"]:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("observer did not retain the guest boot event")
        log.unlink()
    finally:
        observer.stop()
        observer.thread.join(timeout=2)
        assert not observer.thread.is_alive()
    assert "kernel_panic" in json.loads(output.read_text())["events"]


def test_guest_boot_observer_stop_keeps_markers_logged_just_before_it(tmp_path):
    log = tmp_path / "coworkd.log"
    output = tmp_path / "guest-boot.json"
    observer = GuestBootObserver(log, output, "routing-off")
    observer.start()
    log.write_bytes(b"[KERNEL] Kernel panic\n")
    observer.stop()
    assert not observer.thread.is_alive()
    assert "kernel_panic" in json.loads(output.read_text())["events"]


def test_terminal_main_keeps_guest_boot_evidence_when_the_probe_fails(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["terminal.py", "--capability", "routing-off"])
    spec = importlib.util.spec_from_file_location("guest_boot_terminal", SCRIPTS / "terminal.py")
    terminal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(terminal)
    log = tmp_path / "Library/Logs/Claude-3p/coworkd.log"

    def fail_probe(capability):
        log.parent.mkdir(parents=True)
        log.write_bytes(b"[KERNEL] Kernel panic\n")
        raise RuntimeError("original probe failure")

    monkeypatch.setattr(terminal, "run_terminal", fail_probe)
    with pytest.raises(RuntimeError, match="original probe failure"):
        terminal.main()
    evidence = tmp_path / "macos-cowork-evidence/guest-boot-routing-off.json"
    assert "kernel_panic" in json.loads(evidence.read_text())["events"]
