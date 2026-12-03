"""Exercise the generated Cowork display module in the real native extension host."""

import json
import shutil
import subprocess
from pathlib import Path

from ucode.agents.desktop import cowork_routing


def test_native_cowork_stream_display(native_binary, tmp_path):
    """Preserve native permission checks while displaying independent routing decisions."""
    plugin = tmp_path / "plugin"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "ug", "version": "1.0.0", "description": "Cowork routing display"})
    )
    cowork_routing.write_plugin(
        plugin,
        {"workspace": "https://workspace.example", "models": ["system.ai.claude-haiku-5-5"]},
        None,
    )
    shutil.copytree(Path(__file__).with_name("cowork_display_tests"), plugin / "tests")
    for command in ("validate", "test"):
        result = subprocess.run(
            [native_binary, "plugin", command, str(plugin)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "(fail)" not in result.stdout + result.stderr, result.stdout + result.stderr
