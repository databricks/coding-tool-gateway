"""Safety checks for the disposable Cowork VM cache experiment."""

import hashlib
import json
import runpy
from datetime import datetime
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts/cowork-inference/macos/vm-cache-experiment.py"
)


def test_disposable_guard_refuses_an_arbitrary_bundle(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    with pytest.raises(RuntimeError, match="non-disposable"):
        experiment["require_disposable_runner"](tmp_path / "bundle")


def test_cold_start_refuses_existing_bundle_data(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "bundle"
    experiment["require_cold_start"](bundle)
    bundle.mkdir()
    experiment["require_cold_start"](bundle)
    (bundle / "existing").write_text("do not delete")
    with pytest.raises(RuntimeError, match="not empty"):
        experiment["require_cold_start"](bundle)
    assert (bundle / "existing").read_text() == "do not delete"


def test_prune_retains_only_the_matching_compressed_image(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    compressed = bundle / "rootfs.img.zst"
    compressed.write_bytes(b"vendor image")
    (bundle / "rootfs.img").write_bytes(b"runtime image")
    (bundle / ".rootfs.img.origin").write_text("origin")
    expected = hashlib.sha256(b"vendor image").hexdigest()
    inventory = experiment["snapshot"](bundle)
    assert (
        next(item for item in inventory if item["name"] == "rootfs.img.zst")["sha256"] == expected
    )
    experiment["prune"](bundle, expected)
    assert [path.name for path in bundle.iterdir()] == ["rootfs.img.zst"]
    assert compressed.read_bytes() == b"vendor image"


@pytest.mark.parametrize("invalid", ["changed-image", "directory"])
def test_prune_refuses_unexpected_input_before_deleting(tmp_path, invalid):
    experiment = runpy.run_path(str(SCRIPT))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    compressed = bundle / "rootfs.img.zst"
    compressed.write_bytes(b"vendor image")
    other = bundle / "rootfs.img"
    other.write_bytes(b"runtime image")
    if invalid == "directory":
        (bundle / "unexpected").mkdir()
    expected = hashlib.sha256(
        b"other" if invalid == "changed-image" else b"vendor image"
    ).hexdigest()
    with pytest.raises(RuntimeError, match="refusing cleanup"):
        experiment["prune"](bundle, expected)
    assert compressed.exists() and other.exists()


def test_log_capture_excludes_old_and_unrelated_lines(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    log = tmp_path / "cowork_vm_node.log"
    log.write_text("2026-01-01 00:00:00 [info] [VM:start] Startup complete\n")
    checkpoint = experiment["checkpoint"](log)
    with log.open("a") as stream:
        stream.write("2026-01-01 00:00:02 [info] private prompt content\n")
        stream.write("2026-01-01 00:00:03 [info] [VM:start] Startup complete\n")
    output = tmp_path / "captured.log"
    experiment["save_log"](log, checkpoint, datetime(2026, 1, 1, 0, 0, 1), output)
    assert output.read_text() == "2026-01-01 00:00:03 [info] [VM:start] Startup complete"


def test_download_log_capture_rejects_untrusted_urls(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    log = tmp_path / "main.log"
    prefix = "2026-01-01 00:00:03 [info] [download:1] Starting download from "
    url = "https://downloads.claude.ai/vms/linux/x64/" + "a" * 40 + "/rootfs.img.zst"
    log.write_text(prefix + url + "\n" + prefix + url + "?token=private\n")
    output = tmp_path / "captured.log"
    experiment["save_log"](log, (0, ""), datetime(2026, 1, 1, 0, 0, 1), output)
    assert (
        output.read_text()
        == prefix + url + "\n2026-01-01 00:00:03 [rootfs download observed; URL redacted]"
    )
    assert "private" not in output.read_text()


def test_sidecar_reports_only_allowlisted_metadata(tmp_path):
    experiment = runpy.run_path(str(SCRIPT))
    sidecar = tmp_path / ".rootfs.img.origin"
    sidecar.write_text('{"version":"private-value","token":"private-token"}')
    metadata = experiment["sidecar_format"](tmp_path)
    assert metadata == {"format": "json-object", "keys": ["version"]}
    assert "private" not in json.dumps(metadata)
    sidecar.write_text("unrecognized private-token")
    assert experiment["sidecar_format"](tmp_path) == {
        "format": "utf8-text",
        "value": "[not disclosed]",
    }
