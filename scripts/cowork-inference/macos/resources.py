"""Configure native VM resources only on disposable macOS CI runners."""

import json
import os
import stat
import sys
from pathlib import Path


def configure_vm_resources():
    requested = os.environ.get("UG_COWORK_VM_CPU_COUNT", "")
    if not requested:
        return None
    if sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Native VM resource configuration requires disposable macOS CI")
    host_cpus = os.cpu_count()
    if requested != "1" or host_cpus is None or host_cpus <= 3:
        raise ValueError(
            "Native VM resource comparison requires one guest CPU on a host with at least four CPUs"
        )
    path = Path.home() / "Library/Application Support/Claude-3p/claude_desktop_config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+", encoding="utf-8") as config:
        metadata = os.fstat(config.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid():
            raise ValueError("Native Desktop configuration must be an owned regular file")
        raw = config.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Native Desktop configuration exceeds the read bound")
        payload = json.loads(raw) if existed or raw else {}
        if not isinstance(payload, dict):
            raise ValueError("Native Desktop configuration must be an object")
        preferences = payload.setdefault("preferences", {})
        if not isinstance(preferences, dict):
            raise ValueError("Native Desktop preferences must be an object")
        for key in ("vmCpuCount", "vmMemoryGB"):
            value = preferences.get(key, 0)
            if type(value) is not int or value < 0:
                raise ValueError(f"Native Desktop {key} must be a nonnegative integer")
        if preferences.get("vmMemoryGB", 0) not in (0, 4):
            raise ValueError("VM resource comparison must retain the default four GB memory")
        preferences["vmCpuCount"] = 1
        config.seek(0)
        json.dump(payload, config, indent=2)
        config.write("\n")
        config.truncate()
        config.flush()
        config.seek(0)
        if json.load(config) != payload:
            raise RuntimeError("Native VM resource configuration did not round-trip")
    return {"requestedCpuCount": 1, "hostCpuCount": host_cpus, "memoryGB": 4}
