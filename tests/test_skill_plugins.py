"""Codex native skill plugin registration and discovery."""

import asyncio
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from queue import Empty, Queue

import pytest

from ucode import config_io, skill_plugins, skills
from ucode.smart_routing import session_env
from ucode.smart_routing.codex_feedback import CodexSmartRouter, ThreadOwnership


@pytest.fixture
def codex_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config_io, "APP_DIR", tmp_path / "app")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    return tmp_path


def test_rejects_foreign_marketplace_and_preserves_files(codex_env):
    root = codex_env / "app/codex-skill-marketplace"
    root.mkdir(parents=True)
    foreign = root / "foreign"
    foreign.write_text("keep")
    with pytest.raises(RuntimeError, match="not owned"):
        skill_plugins.prepare_codex_plugin(["smart-router"], str(codex_env / "codex-bin"))
    assert foreign.read_text() == "keep"


def test_rejects_conflicting_registration(codex_env):
    config = codex_env / "codex/config.toml"
    config.parent.mkdir()
    config.write_text(
        '[marketplaces.unity-gateway-skills]\nsource_type = "local"\nsource = "/other"\n'
    )
    binary = str(codex_env / "codex-bin")
    with pytest.raises(RuntimeError, match="another source"):
        skill_plugins.prepare_codex_plugin(["smart-router"], binary)
    skill_plugins.remove_codex_plugin(binary)
    assert 'source = "/other"' in config.read_text()


def test_resolves_bare_codex_executable(codex_env, monkeypatch):
    calls = []
    binary = str(codex_env / "bin" / "codex")
    monkeypatch.setattr(skill_plugins.shutil, "which", lambda name: binary)
    monkeypatch.setattr(
        skill_plugins, "_native_command", lambda binary, home, args: calls.append(binary)
    )
    skill_plugins.prepare_codex_plugin(["smart-router"], "codex")
    assert calls == [binary, binary]


def _native_skills(binary: str, env: dict[str, str], cwd: Path) -> list[dict]:
    proc = subprocess.Popen(
        [binary, "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
    )
    try:
        assert proc.stdin and proc.stdout
        replies: Queue[str] = Queue()

        def read_replies():
            assert proc.stdout
            for line in proc.stdout:
                replies.put(line)

        reader = threading.Thread(target=read_replies, daemon=True)
        reader.start()
        requests = [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {"name": "ug-test", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
            },
            {"id": 2, "method": "skills/list", "params": {"cwds": [str(cwd)], "forceReload": True}},
        ]
        for request in requests:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            while True:
                try:
                    reply = json.loads(replies.get(timeout=20))
                except Empty:
                    pytest.fail("Codex did not answer")
                if reply.get("id") == request["id"]:
                    assert "error" not in reply, reply
                    break
        return [skill for data in reply["result"]["data"] for skill in data["skills"]]
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        reader.join(timeout=10)
        if proc.stdin:
            proc.stdin.close()
        if proc.stdout:
            proc.stdout.close()


def test_native_codex_registration_refresh_and_enable(codex_env, monkeypatch):
    binary = os.environ.get("UG_TEST_CODEX_BINARY")
    if not binary:
        pytest.skip("Set UG_TEST_CODEX_BINARY to run native plugin discovery")
    assert binary is not None
    env = os.environ.copy()
    monkeypatch.chdir(codex_env)
    source = codex_env / "bundled"
    source.mkdir()
    for name in ("smart-router", "smart-router-orchestrator"):
        shutil.copytree(skills._skills_source() / name, source / name)
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    previous_path = None
    for names in (
        ["smart-router"],
        ["smart-router", "smart-router-orchestrator"],
        ["smart-router"],
    ):
        skill_plugins.prepare_codex_plugin(names, binary)
        skill_plugins.prepare_codex_plugin(names, binary)
        discovered = [
            s
            for s in _native_skills(binary, env, codex_env)
            if s.get("pluginId") == skill_plugins.CODEX_PLUGIN_ID
        ]
        assert {s["name"] for s in discovered} == {f"ug:{name}" for name in names}
        assert all(s["enabled"] for s in discovered)
        assert all(
            Path(s["path"]).read_text().startswith(f"---\nname: {s['name'].split(':')[1]}\n")
            for s in discovered
        )
        router_path = Path(next(s["path"] for s in discovered if s["name"] == "ug:smart-router"))
        if len(names) == 1:
            assert not (router_path.parent.parent / "smart-router-orchestrator").exists()
        if previous_path is not None and len(names) == 2:
            assert router_path != previous_path
        previous_path = router_path
        assert skill_plugins.installed_codex_skill("smart-router")
    entrypoint = skills.skill_entrypoint(source / "smart-router", "codex")
    entrypoint.write_text(entrypoint.read_text() + "\nUpdated instructions.\n")
    skill_plugins.prepare_codex_plugin(["smart-router"], binary)
    refreshed = next(
        s
        for s in _native_skills(binary, env, codex_env)
        if s.get("pluginId") == skill_plugins.CODEX_PLUGIN_ID
    )
    assert Path(refreshed["path"]) != previous_path
    assert Path(refreshed["path"]).read_text().endswith("Updated instructions.\n")
    config = codex_env / "codex/config.toml"
    config.write_text(config.read_text().replace("enabled = true", "enabled = false"))
    assert not skill_plugins.installed_codex_skill("smart-router")

    monkeypatch.setenv("ENABLE_SMART_ROUTING_SUBAGENT_ONLY", "1")
    monkeypatch.setenv("ISAAC_SMART_ROUTER_FEEDBACK", "0")
    controls = codex_env / "session.json"
    controls.write_text("{}")
    router = CodexSmartRouter(controls)
    router.threads["root"] = ThreadOwnership.ROOT

    def toggle(turn):
        router.before_tui(
            {
                "id": turn,
                "method": "turn/start",
                "params": {
                    "threadId": "root",
                    "input": [{"type": "text", "text": "$ug:smart-router off"}],
                },
            }
        )
        router.observe({"id": turn, "result": {"turn": {"id": turn}}})
        return asyncio.run(
            router.call({"threadId": "root", "turnId": turn, "arguments": {"action": "off"}})
        )

    assert not toggle("disabled")["success"]
    assert session_env.session_routing_enabled(controls)
    skill_plugins.prepare_codex_plugin(["smart-router"], binary)
    assert skill_plugins.installed_codex_skill("smart-router")
    assert any(
        s["name"] == "ug:smart-router" and s["enabled"]
        for s in _native_skills(binary, env, codex_env)
    )
    assert toggle("enabled")["success"]
    assert not session_env.session_routing_enabled(controls)
    skill_plugins.remove_codex_plugin(binary)
    skill_plugins.remove_codex_plugin(binary)
    assert not skill_plugins.installed_codex_skill("smart-router")
    assert not any(
        s.get("pluginId") == skill_plugins.CODEX_PLUGIN_ID
        for s in _native_skills(binary, env, codex_env)
    )
