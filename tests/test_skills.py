"""Tests for skills shipped with Unity Gateway."""

import json
import shlex
from pathlib import Path

import pytest

from ucode import skills
from ucode.constants import AGENT_CLAUDE, AGENT_CODEX
from ucode.smart_routing import orchestrator, session_env


def _write_skill(root: Path, name: str, content: str = "version one") -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(content)
    references = skill / "references"
    references.mkdir()
    (references / "details.md").write_text("details")
    return skill


@pytest.fixture
def bundled_skill(tmp_path, monkeypatch):
    source = tmp_path / "source"
    skill = _write_skill(source, skills.SMART_ROUTER_SKILL)
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    return skill, tmp_path / "home"


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_native_plugin_keeps_skill_frontmatter_and_resources(tmp_path, monkeypatch, agent):
    source = tmp_path / "source"
    skill = _write_skill(source, "future-skill", "---\nname: future-skill\n---\nshared\n")
    selected = "---\nname: future-skill\n---\nharness instructions\n"
    (skill / f"SKILL.{agent}.md").write_text(selected)
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    plugin = tmp_path / "plugin"

    skills.write_plugin_content(plugin, agent, ["future-skill"])

    manifest = json.loads((plugin / f".{agent}-plugin/plugin.json").read_text())
    assert manifest["name"] == "ug"
    assert (plugin / "skills/future-skill/SKILL.md").read_text() == selected
    assert (plugin / "skills/future-skill/references/details.md").read_text() == "details"


@pytest.mark.parametrize(
    ("agent", "root"), [(AGENT_CLAUDE, ".claude/skills"), (AGENT_CODEX, ".codex/skills")]
)
@pytest.mark.parametrize("agent_specific", [False, True])
def test_copies_named_skill_to_agent_directory(bundled_skill, agent, root, agent_specific):
    source_skill, home = bundled_skill
    _write_skill(source_skill.parent, "second-skill")
    if agent_specific:
        source_skill.joinpath("SKILL.md").unlink()
        for name in (AGENT_CLAUDE, AGENT_CODEX):
            source_skill.joinpath(f"SKILL.{name}.md").write_text(f"{name} instructions")

    installed = skills.install_skill(skills.SMART_ROUTER_SKILL, agent, home)

    assert installed == home / root / "smart-router"
    expected = f"{agent} instructions" if agent_specific else "version one"
    assert installed.joinpath("SKILL.md").read_text() == expected
    assert installed.joinpath("references/details.md").read_text() == "details"
    assert not home.joinpath(root, "second-skill").exists()


@pytest.mark.parametrize("entrypoint", ["SKILL.md", "SKILL.codex.md"])
def test_reinstall_replaces_changed_bundle_and_skips_unchanged_bundle(
    bundled_skill, monkeypatch, entrypoint
):
    source_skill, home = bundled_skill
    source_skill.joinpath(entrypoint).write_text("version one")
    installed = skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)

    installed.joinpath("stale.txt").write_text("remove me")
    source_skill.joinpath(entrypoint).write_text("version two")

    installed = skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)

    assert installed.joinpath("SKILL.md").read_text() == "version two"
    assert not installed.joinpath("stale.txt").exists()
    assert set(installed.parent.iterdir()) == {installed}

    def fail_copy(*_args, **_kwargs):
        pytest.fail("unchanged skills should not be replaced")

    monkeypatch.setattr(skills.shutil, "copytree", fail_copy)

    installed_again = skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)

    assert installed_again == installed


@pytest.mark.parametrize("isaac_launch_mode", [None, "omni"])
@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize(
    "payload",
    [
        {"hook_event_name": "UserPromptSubmit"},
        {"hook_event_name": "SessionStart", "source": "compact"},
    ],
)
def test_orchestrator_injects_the_installed_agent_instructions(
    bundled_skill, monkeypatch, agent, payload, isaac_launch_mode
):
    if isaac_launch_mode is None:
        monkeypatch.delenv("ISAAC_LAUNCH_MODE", raising=False)
    else:
        monkeypatch.setenv("ISAAC_LAUNCH_MODE", isaac_launch_mode)
    source_skill, home = bundled_skill
    source = _write_skill(source_skill.parent, skills.SMART_ROUTER_ORCHESTRATOR_SKILL)
    source.joinpath("SKILL.md").unlink()
    for name in (AGENT_CLAUDE, AGENT_CODEX):
        source.joinpath(f"SKILL.{name}.md").write_text(f"{name} instructions")
    installed = skills.install_skill(skills.SMART_ROUTER_ORCHESTRATOR_SKILL, agent, home)
    monkeypatch.setenv("ENABLE_SMART_ROUTER_ORCHESTRATOR", "1")
    monkeypatch.setenv("ENABLE_SMART_ROUTING_SUBAGENT_ONLY", "1")
    session_env.start_session()

    settings = {}
    orchestrator.sync_hooks(settings, agent=agent)
    hook = settings["hooks"][payload["hook_event_name"]][0]["hooks"][0]
    assert shlex.split(hook["command"])[-2:] == ["--agent", agent]
    output = orchestrator.hook_output(payload, agent=agent)

    assert output is not None
    context = output["hookSpecificOutput"]["additionalContext"]
    assert context.endswith(f"\n\n{agent} instructions")
    assert context.endswith(installed.joinpath("SKILL.md").read_text())

    session_env.set_session_environment({"ENABLE_SMART_ROUTING_SUBAGENT_ONLY": "0"})
    output = orchestrator.hook_output(payload, agent=agent)
    assert output["hookSpecificOutput"]["additionalContext"] == orchestrator.DISABLED_CONTEXT
    session_env.set_session_environment({})
    output = orchestrator.hook_output(payload, agent=agent)
    assert output["hookSpecificOutput"]["additionalContext"] == context


def test_uninstalls_one_skill_from_agent_roots(bundled_skill):
    source_skill, home = bundled_skill
    _write_skill(source_skill.parent, "second-skill")
    skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CLAUDE, home)
    skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)
    skills.install_skill("second-skill", AGENT_CODEX, home)

    removed = skills.uninstall_skill(skills.SMART_ROUTER_SKILL, home)

    assert removed == [
        home / ".claude/skills/smart-router",
        home / ".codex/skills/smart-router",
    ]
    assert all(not path.exists() for path in removed)
    assert home.joinpath(".codex/skills/second-skill/SKILL.md").is_file()
    assert skills.uninstall_skill(skills.SMART_ROUTER_SKILL, home) == []


def test_uninstall_unlinks_all_global_aliases_without_removing_targets(tmp_path):
    home = tmp_path / "home"
    aliases = [
        home / root / skills.SMART_ROUTER_SKILL
        for root in (".claude/skills", ".codex/skills", ".agents/skills")
    ]
    targets = [tmp_path / "targets" / str(index) for index in range(len(aliases))]
    for target in targets[:-1]:
        target.mkdir(parents=True)
    for alias, target in zip(aliases, targets, strict=True):
        alias.parent.mkdir(parents=True)
        alias.symlink_to(target)

    removed = skills.uninstall_skill(skills.SMART_ROUTER_SKILL, home)

    assert removed == aliases
    assert all(not alias.is_symlink() for alias in aliases)
    assert all(target.is_dir() for target in targets[:-1])
    assert not targets[-1].exists()


def test_rejects_invalid_install_requests(tmp_path):
    with pytest.raises(ValueError, match="Invalid skill name"):
        skills.install_skill("../smart-router", AGENT_CODEX, tmp_path)
    with pytest.raises(ValueError, match="Invalid skill name"):
        skills.uninstall_skill("../smart-router", tmp_path)
    with pytest.raises(ValueError, match="Unsupported skill agent"):
        skills.install_skill(skills.SMART_ROUTER_SKILL, "other", tmp_path)


def test_codex_discovery_completion_requires_coverage_and_validation(tmp_path, monkeypatch):
    source = Path(__file__).parents[1] / "skills"
    monkeypatch.setattr(skills, "_skills_source", lambda: source)

    installed = skills.install_skill(skills.SMART_ROUTER_ORCHESTRATOR_SKILL, AGENT_CODEX, tmp_path)
    instructions = " ".join(installed.joinpath("SKILL.md").read_text().split())

    assert (
        "The child returns once every obligation is covered and required validation is complete, "
        "or a named blocker prevents completion" in instructions
    )


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_standalone_install_does_not_create_synthetic_aliases(bundled_skill, agent):
    _, home = bundled_skill
    installed = skills.install_skill(skills.SMART_ROUTER_SKILL, agent, home)
    assert (installed / "SKILL.md").is_file()
    assert not (home / skills._alias_path(skills.SMART_ROUTER_SKILL, agent)).exists()
    assert skills.uninstall_agent_skill(skills.SMART_ROUTER_SKILL, agent, home)


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize("symlink", [False, True])
@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_smart_router_alias_preserves_an_existing_user_command(
    tmp_path, monkeypatch, symlink, agent, skill_name
):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    home = tmp_path / "home"
    command = home / (
        f".claude/commands/ug/{skill_name}.md"
        if agent == AGENT_CLAUDE
        else f".codex/skills/ug-{skill_name}/SKILL.md"
    )
    command.parent.mkdir(parents=True)
    target = home / "user-command.md"
    target.write_text("User instructions")
    if symlink:
        command.symlink_to(target)
    else:
        command.write_text("User instructions")
    assert skills.install_skill(skill_name, agent, home).is_dir()
    skills.uninstall_agent_skill(skill_name, agent, home)
    skills.uninstall_skill(skill_name, home)
    assert command.read_text() == "User instructions"
    assert target.read_text() == "User instructions"


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_native_plugin_refresh_keeps_original_name_and_removes_ineligible_skills(
    tmp_path, monkeypatch, agent
):
    source = tmp_path / "source"
    for name in (skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL):
        _write_skill(source, name, f"---\nname: {name}\n---\nFirst version")
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    plugin = tmp_path / "plugin"
    skills.write_plugin_content(
        plugin, agent, [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
    )
    (source / "smart-router/SKILL.md").write_text("---\nname: smart-router\n---\nUpdated version")
    skills.write_plugin_content(plugin, agent, [skills.SMART_ROUTER_SKILL])
    assert (
        plugin / "skills/smart-router/SKILL.md"
    ).read_text() == "---\nname: smart-router\n---\nUpdated version"
    assert not (plugin / "skills/smart-router-orchestrator").exists()


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
def test_native_orchestrator_bundle_has_self_read_resource(tmp_path, monkeypatch, agent):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    name = skills.SMART_ROUTER_ORCHESTRATOR_SKILL
    skills.write_plugin_content(tmp_path, agent, [name])
    skill = tmp_path / "skills" / name
    assert (skill / "SKILL.md").read_bytes() == (skill / f"SKILL.{agent}.md").read_bytes()
    assert (skill / "SKILL.md").read_text().startswith(f"---\nname: {name}\n")


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_non_utf8_alias_is_preserved_on_install_and_removal(
    tmp_path, monkeypatch, agent, skill_name
):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    alias = tmp_path / skills._alias_path(skill_name, agent)
    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"\xffuser content")
    assert skills.install_skill(skill_name, agent, tmp_path).is_dir()
    assert skills.uninstall_agent_skill(skill_name, agent, tmp_path)
    assert alias.read_bytes() == b"\xffuser content"


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_legacy_synthetic_alias_is_removed_during_install(tmp_path, monkeypatch, agent, skill_name):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    alias = tmp_path / skills._alias_path(skill_name, agent)
    alias.parent.mkdir(parents=True)
    alias.write_text(
        skills._claude_alias_text(skill_name)
        if agent == AGENT_CLAUDE
        else f"---\nname: ug:{skill_name}\n---\n" + skills._alias_marker(skill_name)
    )
    skills.install_skill(skill_name, agent, tmp_path)
    assert not alias.exists()


def test_orchestrator_alias_cleanup_preserves_other_files(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    skill_name = skills.SMART_ROUTER_ORCHESTRATOR_SKILL
    skills.install_skill(skill_name, AGENT_CODEX, tmp_path)
    directory = tmp_path / ".codex/skills/ug-smart-router-orchestrator"
    directory.mkdir(parents=True, exist_ok=True)
    other = directory / "user.txt"
    other.write_text("keep")
    skills.uninstall_agent_skill(skill_name, AGENT_CODEX, tmp_path)
    assert other.read_text() == "keep"


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
@pytest.mark.parametrize("global_cleanup", [False, True])
def test_claude_custom_config_installs_and_removes_both_files(
    tmp_path, monkeypatch, skill_name, global_cleanup
):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    custom = tmp_path / "custom"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(custom))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    installed = skills.install_skill(skill_name, AGENT_CLAUDE)
    alias = custom / "commands/ug" / f"{skill_name}.md"
    assert installed == custom / "skills" / skill_name
    assert (installed / "SKILL.md").is_file() and not alias.exists()
    assert not (tmp_path / ".claude" / "skills" / skill_name).exists()
    if global_cleanup:
        assert installed in skills.uninstall_skill(skill_name)
    else:
        assert skills.uninstall_agent_skill(skill_name, AGENT_CLAUDE)
    assert not installed.exists() and not alias.exists()


def test_explicit_home_is_not_redirected_by_config_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "elsewhere"))
    installed = skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CLAUDE, tmp_path / "home")
    assert installed == tmp_path / "home/.claude/skills/smart-router"
    assert not (tmp_path / "elsewhere").exists()


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
@pytest.mark.parametrize("operation", ["install", "agent", "global"])
@pytest.mark.parametrize("alias_kind", ["owned", "foreign", "symlink"])
def test_custom_claude_root_cleans_legacy_ug_paths_without_touching_user_files(
    tmp_path, monkeypatch, skill_name, operation, alias_kind
):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    home, custom = tmp_path / "home", tmp_path / "custom"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "unrelated-config"))
    skills.install_skill(skill_name, AGENT_CLAUDE, home, claude_config_dir=custom)
    legacy = skills.install_skill(skill_name, AGENT_CLAUDE, home)
    alias = home / ".claude/commands/ug" / f"{skill_name}.md"
    alias.parent.mkdir(parents=True, exist_ok=True)
    alias.write_text(skills._claude_alias_text(skill_name))
    other = home / ".claude/skills/user-skill/SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("keep user skill")
    target = tmp_path / "user-command.md"
    target.write_text("keep user command")
    if alias_kind != "owned":
        alias.unlink()
        if alias_kind == "symlink":
            alias.symlink_to(target)
        else:
            alias.write_text("keep user command")
    if operation == "install":
        assert skills.install_skill(
            skill_name, AGENT_CLAUDE, home, claude_config_dir=custom
        ).is_dir()
    elif operation == "agent":
        assert skills.uninstall_agent_skill(
            skill_name, AGENT_CLAUDE, home, claude_config_dir=custom
        )
    else:
        removed = skills.uninstall_skill(skill_name, home, claude_config_dir=custom)
        assert custom / "skills" / skill_name in removed
        assert not (custom / "commands/ug" / f"{skill_name}.md").exists()
    assert not legacy.exists()
    assert other.read_text() == "keep user skill"
    assert target.read_text() == "keep user command"
    if alias_kind == "owned":
        assert not alias.exists()
    else:
        assert alias.read_text() == "keep user command"
        assert alias.is_symlink() is (alias_kind == "symlink")


def test_custom_claude_root_matching_legacy_symlink_keeps_installed_skill(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    custom = tmp_path / "custom"
    custom.symlink_to(home / ".claude", target_is_directory=True)
    installed = skills.install_skill(
        skills.SMART_ROUTER_SKILL, AGENT_CLAUDE, home, claude_config_dir=custom
    )
    assert (installed / "SKILL.md").is_file()
    assert not (custom / "commands/ug/smart-router.md").exists()


def test_custom_root_does_not_clean_unrelated_skill_name(bundled_skill):
    source, home = bundled_skill
    _write_skill(source.parent, "user-skill")
    legacy = skills.install_skill("user-skill", AGENT_CLAUDE, home)
    skills.install_skill("user-skill", AGENT_CLAUDE, home, claude_config_dir=home / "custom")
    assert (legacy / "SKILL.md").read_text() == "version one"


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_custom_alias_conflict_still_cleans_legacy_skill(tmp_path, monkeypatch, skill_name):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    home, custom = tmp_path / "home", tmp_path / "custom"
    skills.install_skill(skill_name, AGENT_CLAUDE, home, claude_config_dir=custom)
    custom_alias = custom / "commands/ug" / f"{skill_name}.md"
    custom_alias.parent.mkdir(parents=True, exist_ok=True)
    custom_alias.write_text("user command")
    legacy = skills.install_skill(skill_name, AGENT_CLAUDE, home)
    skills.install_skill(skill_name, AGENT_CLAUDE, home, claude_config_dir=custom)
    assert custom_alias.read_text() == "user command"
    assert not legacy.exists()


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_bundled_frontmatter_is_not_rewritten_for_native_namespace(
    tmp_path, monkeypatch, skill_name
):
    source = Path(__file__).parents[1] / "skills"
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    skills.write_plugin_content(tmp_path, AGENT_CODEX, [skill_name])
    installed = tmp_path / "skills" / skill_name
    assert (installed / "SKILL.md").read_bytes() == skills.skill_entrypoint(
        source / skill_name, AGENT_CODEX
    ).read_bytes()
    assert (installed / "SKILL.md").read_text().startswith(f"---\nname: {skill_name}\n")
