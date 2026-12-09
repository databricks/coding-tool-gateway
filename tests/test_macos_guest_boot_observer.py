import json
import runpy
import time
from pathlib import Path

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

    log.write_bytes(b"[KERNEL] Kernel panic\n")
    observer.observe()
    assert set(observer.events) == {"kernel_output", "init_started", "kernel_panic"}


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
        raise RuntimeError("original probe failure")
    except RuntimeError as error:
        assert str(error) == "original probe failure"
    finally:
        observer.stop()
        observer.thread.join(timeout=2)
    assert "kernel_panic" in json.loads(output.read_text())["events"]
