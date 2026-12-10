"""Tests for skills shipped with Unity Gateway."""

import shlex
import shutil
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
    assert set(installed.parent.iterdir()) == {installed, installed.parent / "ug-smart-router"}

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
        home / ".claude/commands/ug/smart-router.md",
        home / ".codex/skills/ug-smart-router/SKILL.md",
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
def test_smart_router_command_alias_follows_claude_skill_lifecycle(bundled_skill, agent):
    _, home = bundled_skill
    command = home / ".claude/commands/ug/smart-router.md"
    skills.install_skill(skills.SMART_ROUTER_SKILL, agent, home)
    assert command.is_file() is (agent == AGENT_CLAUDE)
    if agent == AGENT_CLAUDE:
        assert "$ARGUMENTS" in command.read_text()
        skills.install_skill(skills.SMART_ROUTER_SKILL, agent, home)
    assert skills.uninstall_agent_skill(skills.SMART_ROUTER_SKILL, agent, home)
    assert not command.exists()


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize("symlink", [False, True])
def test_smart_router_alias_preserves_an_existing_user_command(bundled_skill, symlink, agent):
    _, home = bundled_skill
    command = home / (
        ".claude/commands/ug/smart-router.md"
        if agent == AGENT_CLAUDE
        else ".codex/skills/ug-smart-router/SKILL.md"
    )
    command.parent.mkdir(parents=True)
    target = home / "user-command.md"
    target.write_text("User instructions")
    if symlink:
        command.symlink_to(target)
    else:
        command.write_text("User instructions")
    assert skills.install_skill(skills.SMART_ROUTER_SKILL, agent, home).is_dir()
    skills.uninstall_agent_skill(skills.SMART_ROUTER_SKILL, agent, home)
    skills.uninstall_skill(skills.SMART_ROUTER_SKILL, home)
    assert command.read_text() == "User instructions"
    assert target.read_text() == "User instructions"


def test_codex_smart_router_alias_copies_current_instructions_and_cleans_up(bundled_skill):
    source, home = bundled_skill
    source.joinpath("SKILL.md").write_text("---\nname: smart-router\n---\nFirst version")
    skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)
    alias = home / ".codex/skills/ug-smart-router/SKILL.md"
    assert "name: ug:smart-router" in alias.read_text()
    assert "First version" in alias.read_text()
    source.joinpath("SKILL.md").write_text("---\nname: smart-router\n---\nUpdated version")
    skills.install_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)
    assert "Updated version" in alias.read_text()
    assert "First version" not in alias.read_text()
    assert skills.uninstall_agent_skill(skills.SMART_ROUTER_SKILL, AGENT_CODEX, home)
    assert not alias.exists()


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize("global_cleanup", [False, True])
def test_orchestrator_alias_refresh_and_cleanup(tmp_path, monkeypatch, agent, global_cleanup):
    source = tmp_path / "source"
    source.mkdir()
    skill_name = skills.SMART_ROUTER_ORCHESTRATOR_SKILL
    shutil.copytree(Path(__file__).parents[1] / "skills" / skill_name, source / skill_name)
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    home = tmp_path / "home"
    alias = home / (
        ".claude/commands/ug/smart-router-orchestrator.md"
        if agent == AGENT_CLAUDE
        else ".codex/skills/ug-smart-router-orchestrator/SKILL.md"
    )
    skills.install_skill(skill_name, agent, home)
    if agent == AGENT_CLAUDE:
        assert "Use the smart-router-orchestrator skill" in alias.read_text()
        assert "$ARGUMENTS" in alias.read_text()
    else:
        assert "name: ug:smart-router-orchestrator\n" in alias.read_text()
        assert "read `SKILL.md` from the skill directory" in alias.read_text()
        entrypoint = source / skill_name / "SKILL.codex.md"
        entrypoint.write_text(entrypoint.read_text() + "\nUpdated workflow.\n")
    skills.install_skill(skill_name, agent, home)
    if agent == AGENT_CODEX:
        assert "Updated workflow." in alias.read_text()
    if global_cleanup:
        assert alias in skills.uninstall_skill(skill_name, home)
    else:
        assert skills.uninstall_agent_skill(skill_name, agent, home)
    assert not alias.exists()
    if agent == AGENT_CODEX:
        assert not alias.parent.exists()


@pytest.mark.parametrize("agent", [AGENT_CLAUDE, AGENT_CODEX])
@pytest.mark.parametrize("symlink", [False, True])
def test_orchestrator_alias_preserves_user_files(tmp_path, monkeypatch, agent, symlink):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    home = tmp_path / "home"
    alias = home / (
        ".claude/commands/ug/smart-router-orchestrator.md"
        if agent == AGENT_CLAUDE
        else ".codex/skills/ug-smart-router-orchestrator/SKILL.md"
    )
    alias.parent.mkdir(parents=True)
    target = tmp_path / "user.md"
    target.write_text("User instructions")
    if symlink:
        alias.symlink_to(target)
    else:
        alias.write_text("User instructions")
    assert skills.install_skill(skills.SMART_ROUTER_ORCHESTRATOR_SKILL, agent, home).is_dir()
    skills.uninstall_skill(skills.SMART_ROUTER_ORCHESTRATOR_SKILL, home)
    assert alias.read_text() == target.read_text() == "User instructions"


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


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_claude_legacy_alias_is_migrated_and_marked_alias_refreshes(
    tmp_path, monkeypatch, skill_name
):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    alias = tmp_path / skills._alias_path(skill_name, AGENT_CLAUDE)
    alias.parent.mkdir(parents=True)
    alias.write_text(skills._claude_alias_text(skill_name, legacy=True))
    skills.install_skill(skill_name, AGENT_CLAUDE, tmp_path)
    assert alias.read_text().startswith(f"---\nug-owner: {skill_name}\n")
    alias.write_text(f"---\nug-owner: {skill_name}\n---\nOlder generated content\n")
    skills.install_skill(skill_name, AGENT_CLAUDE, tmp_path)
    assert "Older generated content" not in alias.read_text()
    assert skills.uninstall_agent_skill(skill_name, AGENT_CLAUDE, tmp_path)
    assert not alias.exists()


def test_orchestrator_alias_cleanup_preserves_other_files(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    skill_name = skills.SMART_ROUTER_ORCHESTRATOR_SKILL
    skills.install_skill(skill_name, AGENT_CODEX, tmp_path)
    directory = tmp_path / ".codex/skills/ug-smart-router-orchestrator"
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
    assert (installed / "SKILL.md").is_file() and alias.is_file()
    assert not (tmp_path / ".claude" / "skills" / skill_name).exists()
    if global_cleanup:
        assert alias in skills.uninstall_skill(skill_name)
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
        assert custom / "commands/ug" / f"{skill_name}.md" in removed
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
    assert (custom / "commands/ug/smart-router.md").is_file()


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
    custom_alias.write_text("user command")
    legacy = skills.install_skill(skill_name, AGENT_CLAUDE, home)
    skills.install_skill(skill_name, AGENT_CLAUDE, home, claude_config_dir=custom)
    assert custom_alias.read_text() == "user command"
    assert not legacy.exists()


@pytest.mark.parametrize(
    "skill_name", [skills.SMART_ROUTER_SKILL, skills.SMART_ROUTER_ORCHESTRATOR_SKILL]
)
def test_bundled_skill_frontmatter_and_codex_alias_rewrite(tmp_path, monkeypatch, skill_name):
    source = Path(__file__).parents[1] / "skills"
    monkeypatch.setattr(skills, "_skills_source", lambda: source)
    for agent in (AGENT_CLAUDE, AGENT_CODEX):
        entrypoint = skills.skill_entrypoint(source / skill_name, agent)
        assert entrypoint.read_text().startswith(f"---\nname: {skill_name}\n")
    skills.install_skill(skill_name, AGENT_CODEX, tmp_path)
    alias = tmp_path / ".codex/skills" / f"ug-{skill_name}" / "SKILL.md"
    text = alias.read_text()
    assert text.startswith(f"---\nname: ug:{skill_name}\n")
    if skill_name == skills.SMART_ROUTER_ORCHESTRATOR_SKILL:
        assert "read `SKILL.md` from the skill directory" in text
        assert (alias.parent / "SKILL.md").is_file()
