"""Extract bounded VM startup implementation contexts from a verified Desktop archive."""

import hashlib
import json
import struct
import sys
from pathlib import Path

STRONG_MARKERS = (
    "vmCpuCount",
    "vmStartupStep",
    "VMConnectionTimeoutError",
)
CONTROL_MARKERS = (
    "function pP(",
    "pP=",
    "function fir(",
    "fir=",
    "function WK(",
    "isVirtualizationSupported",
    "cpuCount",
    "CPUCount",
    "startVM(",
)
CONTEXT_BYTES = 3500
MAX_OUTPUT_BYTES = 180_000


def archive_files(files, prefix=""):
    for name, entry in files.items():
        path = prefix + name
        if "files" in entry:
            yield from archive_files(entry["files"], path + "/")
        elif not entry.get("unpacked") and "offset" in entry:
            yield path, entry


def inspect(archive, destination):
    destination.mkdir(parents=True, exist_ok=True)
    native_files = []
    app_root = archive.parent.parent
    if app_root.name == "Contents" and app_root.parent.suffix == ".app":
        for pattern in ("*.node", "*.swift", "*.h"):
            for path in app_root.rglob(pattern):
                if "Electron Framework.framework" in str(path) or len(native_files) >= 100:
                    continue
                native_files.append(
                    {"path": str(path.relative_to(app_root)), "size": path.stat().st_size}
                )
    (destination / "native-api-files.json").write_text(json.dumps(native_files, indent=2) + "\n")
    contexts = []
    inventory = []
    total = 0
    with archive.open("rb") as source:
        prefix = source.read(16)
        header_size = struct.unpack_from("<I", prefix, 12)[0]
        if not 0 < header_size < 20_000_000:
            raise ValueError("Unexpected ASAR header size")
        header = json.loads(source.read(header_size))
        data_offset = 8 + struct.unpack_from("<I", prefix, 4)[0]
        for path, entry in archive_files(header["files"]):
            size = entry.get("size", 0)
            if not path.endswith((".js", ".cjs", ".mjs")) or not 0 < size < 100_000_000:
                continue
            source.seek(data_offset + int(entry["offset"]))
            raw = source.read(size)
            code = raw.decode("utf-8", errors="replace")
            strong = [marker for marker in STRONG_MARKERS if marker in code]
            if not strong:
                continue
            inventory.append(
                {
                    "path": path,
                    "size": size,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "markers": strong,
                }
            )
            spans = [(0, 10_000)] if path.endswith("index.chunk-BBUaTQ8d.js") else []
            for marker in (*STRONG_MARKERS, *CONTROL_MARKERS):
                offset = 0
                for _ in range(8):
                    match = code.find(marker, offset)
                    if match < 0:
                        break
                    spans.append(
                        (max(0, match - CONTEXT_BYTES), min(len(code), match + CONTEXT_BYTES))
                    )
                    offset = match + len(marker)
            merged = []
            for start, end in sorted(spans):
                if merged and start <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
                else:
                    merged.append((start, end))
            for start, end in merged:
                snippet = f"\nFILE {path} CHARACTERS {start}:{end}\n{code[start:end]}\n"
                if total + len(snippet.encode()) > MAX_OUTPUT_BYTES:
                    break
                contexts.append(snippet)
                total += len(snippet.encode())
    (destination / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
    (destination / "vm-startup-contexts.txt").write_text("".join(contexts))
    if not inventory or not contexts:
        raise ValueError("No native VM startup implementation found in the ASAR JavaScript")
    print(f"Saved {len(contexts)} bounded contexts from {len(inventory)} matching files")


if __name__ == "__main__":
    inspect(Path(sys.argv[1]), Path(sys.argv[2]))
