"""Read-only inspection of display interfaces in the signed Desktop bundle."""

import json
import os
import struct
from pathlib import Path

terms = (
    "turn.step",
    "hooks.modules",
    "pluginConfigs",
    "modConfig",
    "hook_system_message",
    "systemMessage",
    "task_started",
    "task_progress",
    "resolvedModel",
    "subagent_type",
    "displayContent",
    "agent_progress",
    "ui_log",
    "ui_toast",
    "informational",
    "pluginAppended",
)
archive = Path("/Applications/Claude.app/Contents/Resources/app.asar")
output = Path(os.environ["RUNNER_TEMP"]) / "macos-cowork-evidence/display-protocol.json"
with archive.open("rb") as stream:
    _, size, _, length = struct.unpack("<IIII", stream.read(16))
    header = json.loads(stream.read(length))
    matches = []

    def inspect(files, parent=""):
        for name, entry in files.items():
            path = parent + name
            if "files" in entry:
                inspect(entry["files"], path + "/")
                continue
            if not path.endswith((".js", ".cjs", ".mjs")) or "offset" not in entry:
                continue
            if entry.get("size", 0) > 60_000_000:
                continue
            stream.seek(8 + size + int(entry["offset"]))
            text = stream.read(entry["size"]).decode("utf-8", errors="replace")
            for term in terms:
                start = 0
                for _ in range(6):
                    found = text.find(term, start)
                    if found < 0:
                        break
                    matches.append(
                        {
                            "file": path,
                            "term": term,
                            "context": text[max(0, found - 500) : found + 1000],
                        }
                    )
                    start = found + len(term)

    inspect(header["files"])
output.write_text(json.dumps(matches, indent=2))
print(f"Recorded {len(matches)} bounded display-interface excerpts")
