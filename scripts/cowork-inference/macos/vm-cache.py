"""Reuse vendor downloads while each CI job creates a fresh Cowork VM."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOTFS_ARCHIVE = "rootfs.img.zst"
ORIGIN_FILES = (".rootfs.img.origin", ".rootfs.img.zst.origin")
CACHE_FILES = (ROOTFS_ARCHIVE, *ORIGIN_FILES)
MANIFEST = "manifest.json"


def regular_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing regular cache file: {path.name}")
    return path


def digest(path):
    with regular_file(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_origin(directory):
    origins = []
    for name in ORIGIN_FILES:
        path = regular_file(directory / name)
        if path.stat().st_size > 128:
            raise ValueError("Oversized VM origin metadata")
        value = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("Invalid VM origin metadata")
        origins.append(value)
    if len(set(origins)) != 1:
        raise ValueError("VM archive and image origins differ")
    return origins[0]


def stage_cache(bundle, cache, desktop_sha256, architecture):
    if bundle.is_symlink() or not bundle.is_dir():
        raise ValueError("VM bundle is not a regular directory")
    origin = read_origin(bundle)
    archive = regular_file(bundle / ROOTFS_ARCHIVE)
    if archive.stat().st_size == 0:
        raise ValueError("Empty VM archive")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache.parent, prefix="cowork-vm-stage-") as temporary:
        staged = Path(temporary) / "cache"
        staged.mkdir()
        for name in CACHE_FILES:
            shutil.copyfile(regular_file(bundle / name), staged / name)
        if read_origin(staged) != origin:
            raise ValueError("VM origin changed during staging")
        manifest = {
            "version": 1,
            "desktop_sha256": desktop_sha256,
            "architecture": architecture,
            "origin": origin,
            "sha256": digest(staged / ROOTFS_ARCHIVE),
            "size": (staged / ROOTFS_ARCHIVE).stat().st_size,
        }
        (staged / MANIFEST).write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        if cache.is_symlink():
            raise ValueError("Cache directory is a symlink")
        if cache.exists():
            shutil.rmtree(cache)
        staged.rename(cache)
    return manifest


def restore_cache(cache, bundle, desktop_sha256, architecture):
    if not cache.exists():
        return False, "miss"
    if bundle.exists() or bundle.is_symlink():
        return False, "existing-bundle"
    try:
        if cache.is_symlink() or not cache.is_dir():
            raise ValueError("Cache is not a regular directory")
        if {path.name for path in cache.iterdir()} != {*CACHE_FILES, MANIFEST}:
            raise ValueError("Unexpected cache contents")
        manifest_path = regular_file(cache / MANIFEST)
        if manifest_path.stat().st_size > 4096:
            raise ValueError("Oversized cache manifest")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or any(
            manifest.get(key) != expected
            for key, expected in (
                ("version", 1),
                ("desktop_sha256", desktop_sha256),
                ("architecture", architecture),
            )
        ):
            raise ValueError("Cache build or architecture mismatch")
        if read_origin(cache) != manifest.get("origin"):
            raise ValueError("Cache origin mismatch")
        archive = regular_file(cache / ROOTFS_ARCHIVE)
        if archive.stat().st_size == 0 or archive.stat().st_size != manifest.get("size"):
            raise ValueError("Cache archive size mismatch")
        if digest(archive) != manifest.get("sha256"):
            raise ValueError("Cache archive checksum mismatch")
        bundle.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            dir=bundle.parent, prefix="cowork-vm-restore-"
        ) as temporary:
            staged = Path(temporary) / "bundle"
            staged.mkdir()
            for name in CACHE_FILES:
                shutil.copyfile(regular_file(cache / name), staged / name)
            staged.rename(bundle)
    except (OSError, ValueError) as exc:
        print(f"::warning::Ignoring Cowork VM download cache: {exc}")
        return False, "invalid"
    return True, "restored"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("restore", "stage"))
    args = parser.parse_args()
    if sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run on a disposable macOS GitHub Actions runner")
    desktop_sha256 = os.environ["CLAUDE_DESKTOP_MACOS_SHA256"]
    architecture = os.environ["RUNNER_ARCH"]
    if not re.fullmatch(r"[0-9a-f]{64}", desktop_sha256) or architecture != "X64":
        raise ValueError("Unsupported Cowork VM cache build or architecture")
    cache = Path(os.environ["RUNNER_TEMP"]) / "cowork-vm-download-cache"
    bundle = Path.home() / "Library/Application Support/Claude-3p/vm_bundles/claudevm.bundle"
    if args.action == "stage":
        manifest = stage_cache(bundle, cache, desktop_sha256, architecture)
        print(f"Staged Cowork rootfs download: {manifest['size']} bytes")
        return
    restored, status = restore_cache(cache, bundle, desktop_sha256, architecture)
    print(f"Cowork VM download cache: {status}")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"restored={str(restored).lower()}\n")
    evidence = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence"
    evidence.mkdir(exist_ok=True)
    (evidence / "vm-cache.json").write_text(json.dumps({"status": status}), encoding="utf-8")


if __name__ == "__main__":
    main()
