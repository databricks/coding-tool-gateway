import hashlib
import json
import os
import re
import shutil
from pathlib import Path

bundle = Path.home() / "Library/Application Support/Claude-3p/vm_bundles/claudevm.bundle"
staging = Path(os.environ["RUNNER_TEMP"]) / "cowork-vm-cache-probe"
staging.mkdir()
names = ("rootfs.img", "vmlinuz", "initrd", "initrd-micro")
allowed = {
    item
    for name in names
    for item in (name + ".zst", "." + name + ".origin", "." + name + ".zst.origin")
}
inventory = []
for path in sorted(bundle.iterdir()):
    entry = {"name": path.name, "bytes": path.lstat().st_size, "symlink": path.is_symlink()}
    if path.name in allowed and path.is_file() and not path.is_symlink():
        if path.name.endswith(".origin"):
            value = path.read_text()
            if not re.fullmatch(r"[0-9a-f]{40}\s*", value):
                raise ValueError("Unexpected origin format: " + path.name)
            entry["origin"] = value.strip()
        with path.open("rb") as source:
            entry["sha256"] = hashlib.file_digest(source, "sha256").hexdigest()
        shutil.copyfile(path, staging / path.name)
    inventory.append(entry)
report = {"desktop_sha256": os.environ["CLAUDE_DESKTOP_MACOS_SHA256"], "files": inventory}
(staging / "inventory.json").write_text(json.dumps(report, indent=2))
evidence = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence/vm-cache-inventory.json"
evidence.write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
