"""MDM filesystem lifecycle with external workspace and machine ownership boundaries replaced."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.test_desktop_bundle import system_source as system_source
from ucode import (
    managed_config,
    skills_download,
)
from ucode.agents.desktop import cowork, mdm, setup
from ucode.databricks import AnthropicModelCatalog
from ucode.skills_api import SkillRef

WORKSPACE = "https://workspace.example"
SKILL = SkillRef("main", "team", "review", "review")
RUNTIME = {
    "python": "/opt/unitygateway/venv/bin/python",
    "claude": "/opt/unitygateway/bin/claude",
    "databricks": "/opt/unitygateway/bin/databricks",
}


@pytest.fixture
def device(system_source, monkeypatch, tmp_path):
    tmp_path.chmod(0o755)
    shutil.rmtree(tmp_path / "Native")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(mdm, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(mdm, "MDM_ROOT", tmp_path / "machine/mdm")
    monkeypatch.setattr(mdm, "POLICY_PATH", tmp_path / "machine/policy.plist")
    # These temporary directories belong to the test runner, not root. Validate ownership separately.
    monkeypatch.setattr(mdm, "_check_machine_path", lambda *a, **kw: None)
    monkeypatch.setattr(mdm, "_runtime", lambda: dict(RUNTIME))
    monkeypatch.setattr(mdm, "validate_cli_discovery", lambda: None)
    state = SimpleNamespace(
        source=system_source,
        home=home,
        manifest={
            "enabled_agents": [
                {"agent": "CODING_AGENT_CLAUDE_CODE", "config": {"tracing": {"enabled": True}}}
            ],
            "mcp_servers": {"names": ["system.ai.slack"]},
            "skills": {"names": [SKILL.fqn]},
        },
        skill=b"---\nname: review\ndescription: Review code\n---\nCheck tests.\n",
    )
    state.auth = Mock(return_value="provisioning-secret")
    monkeypatch.setattr(mdm.databricks, "get_databricks_token", state.auth)
    monkeypatch.setattr(
        managed_config, "fetch_managed_coding_agent_configs", lambda *a: ([state.manifest], None)
    )
    monkeypatch.setattr(
        setup,
        "list_anthropic_model_catalog",
        lambda *a, **kw: AnthropicModelCatalog(
            model_ids=["system.ai.claude-sonnet-4-6", "system.ai.gpt-5", "main.models.custom"],
            model_id_to_display_name={},
        ),
    )
    monkeypatch.setattr(skills_download, "get_skill", lambda *a: SKILL)
    monkeypatch.setattr(
        skills_download,
        "fetch_skill_bundle",
        lambda *a: ({"SKILL.md": state.skill, "asset.bin": b"\x00\xff"}, None),
    )
    return state


def _snapshot(device):
    return {
        "source": cowork._marketplace_files(device.source),
        "mdm": cowork._marketplace_files(mdm.MDM_ROOT),
        "policy": mdm.POLICY_PATH.read_bytes(),
    }


@pytest.mark.skipif(os.name == "nt", reason="macOS wrapper requires a POSIX shell")
def test_runtime_wrapper_discards_provisioning_credentials_and_preserves_user_context(tmp_path):
    runtime = dict(RUNTIME)
    executable = tmp_path / "shared python"
    # Observe the interpreter boundary without invoking an agent, API, or authentication.
    observe = "import json,os,sys; print(json.dumps({'env':dict(os.environ),'args':sys.argv[1:]}))"
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(observe)} "$@"\n'
    )
    executable.chmod(0o755)
    runtime["python"] = str(executable)
    wrapper = tmp_path / "ug"
    wrapper.write_bytes(mdm._runtime_script(runtime))
    wrapper.chmod(0o755)
    overrides = dict.fromkeys(
        (
            "DATABRICKS_BEARER",
            "DATABRICKS_BEARER_COMMAND",
            "DATABRICKS_TOKEN",
            "DATABRICKS_CLIENT_SECRET",
            "DATABRICKS_CONFIG_FILE",
            "PYTHONHOME",
            "PYTHONPATH",
        ),
        "provisioner-only",
    )
    result = subprocess.run(
        [str(wrapper), "mcp-proxy", "--profile", "user profile"],
        env={**os.environ, **overrides, "CLAUDE_HELPER_CONTEXT": "interactive"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    observed = json.loads(result.stdout)
    assert not (set(overrides) & set(observed["env"]))
    assert observed["env"]["CLAUDE_HELPER_CONTEXT"] == "interactive"
    assert observed["args"] == ["-I", "-m", "ucode.cli", "mcp-proxy", "--profile", "user profile"]
    assert observed["env"]["PATH"].split(":")[:2] == [str(mdm.MDM_ROOT), "/opt/unitygateway/bin"]
