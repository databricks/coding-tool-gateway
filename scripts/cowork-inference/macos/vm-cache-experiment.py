"""Disposable CI-only experiment; never use on a persistent machine."""

import hashlib
import json
import os
import re
import runpy
import stat
import sys
import time
from datetime import datetime
from pathlib import Path

from ucode.os_compatibility import subprocess_cross_os as process

redact = runpy.run_path(str(Path(__file__).with_name("diagnostics.py")))["redact"]
BUNDLE = Path.home() / "Library/Application Support/Claude-3p/vm_bundles/claudevm.bundle"
LOGS = Path.home() / "Library/Logs/Claude-3p"
EVIDENCE = Path(os.environ.get("RUNNER_TEMP", "")) / "vm-cache-experiment"
ROOTFS = "rootfs.img.zst"


def require_cold_start(bundle):
    if bundle.exists() and any(bundle.iterdir()):
        raise RuntimeError("VM bundle is not empty; refusing the cold-start experiment")


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def snapshot(bundle):
    entries = []
    for path in sorted(bundle.rglob("*")):
        info = path.lstat()
        item = {"name": redact(str(path.relative_to(bundle))), "size": info.st_size}
        if stat.S_ISREG(info.st_mode):
            item["type"] = "file"
            try:
                item["sha256"] = digest(path)
                after = path.stat()
                item["changed"] = (info.st_size, info.st_mtime_ns) != (
                    after.st_size,
                    after.st_mtime_ns,
                )
            except OSError as exc:
                item["error"] = type(exc).__name__
        elif stat.S_ISDIR(info.st_mode):
            item["type"] = "directory"
        elif stat.S_ISLNK(info.st_mode):
            item["type"] = "symlink"
        else:
            item["type"] = "other"
        entries.append(item)
    return entries


def sidecar_format(bundle):
    sidecar = bundle / ".rootfs.img.origin"
    if not sidecar.is_file() or sidecar.is_symlink():
        return {"format": "missing"}
    if sidecar.stat().st_size > 4096:
        return {"format": "oversized"}
    try:
        text = sidecar.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        return {"format": "binary"}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        value = None
    if isinstance(value, dict):
        allowed = {"url", "version", "sha256", "checksum", "source", "origin", "size"}
        return {"format": "json-object", "keys": sorted(k for k in value if k in allowed)}
    if re.fullmatch(r"[0-9a-fA-F]{40,64}", text):
        return {"format": "hex", "length": len(text)}
    if re.fullmatch(
        r"https://downloads\.claude\.ai/vms/linux/x64/[0-9a-f]{40}/rootfs\.img(?:\.zst)?", text
    ):
        return {"format": "vendor-url", "value": text}
    return {"format": "utf8-text", "value": "[not disclosed]"}


def checkpoint(path):
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return 0, ""
    return len(data), hashlib.sha256(data).hexdigest()


def fresh(path, saved):
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return ""
    offset, prefix = saved
    if len(data) < offset or (prefix and hashlib.sha256(data[:offset]).hexdigest() != prefix):
        offset = 0
    return data[offset:].decode("utf-8", errors="replace")


def wait_ready(path, saved, since, app, started, seconds=360):
    deadline = started + seconds
    while time.monotonic() < deadline:
        ready = None
        for line in fresh(path, saved).splitlines():
            try:
                at = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if at <= since:
                continue
            if any(
                marker in line
                for marker in (
                    "[VM:start] Beginning startup",
                    "[VM:start] Startup failed",
                    "[VM:start] Auto-reinstalling",
                    "[VM:shutdown] App quit",
                )
            ):
                ready = None
            elif "[VM:start] Startup complete" in line or "[startVM] VM already connected" in line:
                ready = line
        if app.poll() is not None:
            raise RuntimeError("Desktop exited before VM readiness")
        if ready:
            return {
                "elapsedSeconds": round(time.monotonic() - started, 3),
                "readinessLine": redact(ready[:1000]),
            }
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise RuntimeError("VM experiment timed out waiting for readiness")


def save_log(path, saved, since, destination):
    allowed = (
        "[VM:start]",
        "[VM:steps]",
        "[Bundle:status]",
        "[Bundle:sweep]",
        "[downloadVM]",
        "[cache]",
        "[warm]",
        "[VM:shutdown]",
    )
    if not path.is_file():
        destination.write_text("[log missing]\n", encoding="utf-8")
        return
    lines = []
    for line in fresh(path, saved).splitlines():
        try:
            at = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if at <= since:
            continue
        if path.name == "cowork_vm_node.log" and any(token in line for token in allowed):
            lines.append(redact(line[:1000]))
        elif path.name == "main.log" and "Starting download" in line and "rootfs.img.zst" in line:
            if re.search(
                r"Starting download from https://downloads\.claude\.ai/vms/linux/x64/[0-9a-f]{40}/rootfs\.img\.zst$",
                line,
            ):
                lines.append(redact(line[:1000]))
            else:
                lines.append(f"{line[:19]} [rootfs download observed; URL redacted]")
    text = "\n".join(lines)
    if len(text) > 100000:
        text = text[:50000] + "\n[log truncated]\n" + text[-49900:]
    destination.write_text(text, encoding="utf-8")


def require_disposable_runner(bundle):
    if (
        sys.platform != "darwin"
        or os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.environ.get("GITHUB_REPOSITORY") != "databricks/unity-gateway"
        or os.environ.get("GITHUB_HEAD_REF") != "lilly-luo/cowork-vm-cache-experiment"
        or not os.environ.get("RUNNER_TEMP")
        or not Path(os.environ["RUNNER_TEMP"]).is_absolute()
        or bundle.is_symlink()
        or bundle.resolve()
        != Path("/Users/runner/Library/Application Support/Claude-3p/vm_bundles/claudevm.bundle")
    ):
        raise RuntimeError("Refusing to alter a non-disposable VM bundle")


def prune(bundle, expected_sha):
    rootfs = bundle / ROOTFS
    entries = list(bundle.iterdir())
    if rootfs.is_symlink() or not rootfs.is_file() or digest(rootfs) != expected_sha:
        raise RuntimeError("Compressed rootfs missing or changed; refusing cleanup")
    if any(not (entry.is_file() or entry.is_symlink()) for entry in entries):
        raise RuntimeError("Unexpected bundle entry; refusing cleanup")
    for entry in entries:
        if entry.name != ROOTFS:
            entry.unlink()


def analyze():
    before = json.loads((EVIDENCE / "before.json").read_text())
    after = json.loads((EVIDENCE / "after.json").read_text())
    ready = json.loads((EVIDENCE / "second-ready.json").read_text())
    vm_log = (EVIDENCE / "second-vm.log").read_text()
    main_log = (EVIDENCE / "second-main.log").read_text()
    downloaded = (
        "rootfs.img not found, downloading" in vm_log
        or "rootfs.img.zst" in main_log
        or "[rootfs download observed; URL redacted]" in main_log
    )
    cached = "Decompressing rootfs.img from cached" in vm_log
    validated = "rootfs.img checksum validated" in vm_log
    first = next((item for item in before["entries"] if item["name"] == ROOTFS), {})
    incomplete = any(
        marker in text
        for text in (vm_log, main_log)
        for marker in ("[log missing]", "[log truncated]")
    )
    result = {
        "reusedWithoutObservedDownload": None
        if incomplete
        else cached and validated and not downloaded,
        "logIncomplete": incomplete,
        "downloadObserved": downloaded,
        "cachedDecompressionObserved": cached,
        "checksumValidated": validated,
        "firstSha256": first.get("sha256"),
        "afterSha256": after.get("sha256"),
        "sidecar": before["sidecar"],
        **ready,
    }
    (EVIDENCE / "result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


def main():
    require_disposable_runner(BUNDLE)
    if sys.argv[1:] == ["analyze"]:
        analyze()
        return
    if sys.argv[1:] != ["prune"]:
        raise RuntimeError("Expected prune or analyze")
    before = json.loads((EVIDENCE / "before.json").read_text())
    after = json.loads((EVIDENCE / "after.json").read_text())
    first = next((item for item in before["entries"] if item["name"] == ROOTFS), None)
    if (
        not after.get("shutdownClean")
        or not first
        or first.get("changed")
        or not first.get("sha256")
        or first.get("sha256") != after.get("sha256")
    ):
        raise RuntimeError("Compressed rootfs missing or changed across shutdown; refusing cleanup")
    processes = process.run(
        ["/usr/bin/pgrep", "-f", "/Applications/Claude.app/Contents/"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if processes.returncode != 1:
        raise RuntimeError("Claude processes may still be running; refusing cleanup")
    prune(BUNDLE, after["sha256"])
    (EVIDENCE / "pruned.json").write_text(
        json.dumps({"sha256": after["sha256"], "size": after["size"]}, indent=2)
    )
    print("Pruned disposable bundle; retained compressed rootfs", flush=True)


if __name__ == "__main__":
    main()
