"""Install skills shipped with Unity Gateway."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from contextlib import suppress
from importlib.metadata import distribution
from pathlib import Path

from ucode.config_io import write_json_file
from ucode.constants import (
    AGENT_CLAUDE,
    AGENT_CODEX,
    SMART_ROUTER_ORCHESTRATOR_SKILL,
    SMART_ROUTER_SKILL,
    UG_PLUGIN_NAME,
    UG_SKILL_PREFIX,
)

_SKILL_ROOTS = {AGENT_CLAUDE: ".claude/skills", AGENT_CODEX: ".codex/skills"}
_LEGACY_SKILL_ROOTS = (".agents/skills",)
_SKILL_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_ALIASED_SKILLS = (SMART_ROUTER_SKILL, SMART_ROUTER_ORCHESTRATOR_SKILL)


def _alias_path(skill_name: str, agent: str) -> Path:
    namespace = UG_SKILL_PREFIX.removesuffix(":")
    if agent == AGENT_CLAUDE:
        return Path(f".claude/commands/{namespace}/{skill_name}.md")
    return Path(f".codex/skills/{namespace}-{skill_name}/SKILL.md")


def _claude_root(home: Path | None, claude_config_dir: Path | None) -> Path:
    if claude_config_dir is not None:
        return claude_config_dir
    if home is None and os.environ.get("CLAUDE_CONFIG_DIR"):
        return Path(os.environ["CLAUDE_CONFIG_DIR"])
    return (Path.home() if home is None else home) / ".claude"


def _alias_location(skill_name: str, agent: str, base: Path, claude_root: Path) -> Path:
    path = _alias_path(skill_name, agent)
    return claude_root / path.relative_to(".claude") if agent == AGENT_CLAUDE else base / path


def _alias_marker(skill_name: str) -> str:
    title = "Smart Router" if skill_name == SMART_ROUTER_SKILL else "Smart Router Orchestrator"
    return f"\n<!-- Unity Gateway {title} alias -->\n"


def _claude_alias_text(skill_name: str, *, legacy: bool = False) -> str:
    description = (
        "Control Unity Gateway Smart Router"
        if skill_name == SMART_ROUTER_SKILL
        else "Use Unity Gateway Smart Router Orchestrator"
    )
    marker = "" if legacy else f"ug-owner: {skill_name}\n"
    return (
        f"---\n{marker}description: {description}\n---\n"
        f"Use the {skill_name} skill with these arguments: $ARGUMENTS.\n"
    )


def _skills_source() -> Path:
    installed = Path(str(distribution("unity-gateway").locate_file("skills")))
    if installed.is_dir():
        return installed
    return Path(__file__).resolve().parents[2] / "skills"


def _validate_skill_name(skill_name: str) -> None:
    if _SKILL_NAME_PATTERN.fullmatch(skill_name) is None:
        raise ValueError(f"Invalid skill name: {skill_name!r}")


def skill_entrypoint(skill_dir: Path, agent: str) -> Path:
    entrypoint = skill_dir / f"SKILL.{agent}.md"
    return entrypoint if entrypoint.is_file() else skill_dir / "SKILL.md"


def write_plugin_content(plugin_dir: Path, agent: str, skill_names: list[str]) -> None:
    """Write unmodified bundled skills with the native plugin identity."""
    if agent not in _SKILL_ROOTS:
        raise ValueError(f"Unsupported skill agent: {agent!r}")
    _remove_skill_path(plugin_dir / "skills")
    for name in skill_names:
        _validate_skill_name(name)
        source = _skills_source() / name
        entrypoint = skill_entrypoint(source, agent)
        if not entrypoint.is_file() or _bundle_digest(source, entrypoint=entrypoint) is None:
            raise RuntimeError(f"Unity Gateway's `{name}` skill resource is invalid.")
        destination = plugin_dir / "skills" / name
        _remove_skill_path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination)
        shutil.copy2(entrypoint, destination / "SKILL.md")
    manifest = {"name": UG_PLUGIN_NAME, "version": "1.0.0"}
    if agent == AGENT_CODEX:
        manifest["skills"] = "./skills/"
    write_json_file(plugin_dir / f".{agent}-plugin" / "plugin.json", manifest)


def _remove_skill_path(destination: Path) -> bool:
    """Remove an existing skill path so an install is an exact replacement."""
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
        return True
    if destination.is_dir():
        shutil.rmtree(destination)
        return True
    return False


def _bundle_digest(skill_dir: Path, *, entrypoint: Path | None = None) -> str | None:
    """Digest a skill's paths and contents, or return None for an invalid bundle."""
    if skill_dir.is_symlink() or not skill_dir.is_dir():
        return None

    digest = hashlib.sha256()
    try:
        paths = {path.relative_to(skill_dir): path for path in skill_dir.rglob("*")}
        if entrypoint is not None:
            # Compare the bundle as installed, with the selected instructions at SKILL.md.
            paths[Path("SKILL.md")] = entrypoint
        for relative, path in sorted(paths.items()):
            if path.is_symlink():
                return None
            if path.is_file():
                kind = b"f"
                content = hashlib.sha256(path.read_bytes()).digest()
            elif path.is_dir():
                kind = b"d"
                content = b""
            else:
                return None
            digest.update(kind + b"\0" + relative.as_posix().encode() + b"\0" + content)
    except OSError:
        return None
    return digest.hexdigest()


def install_skill(
    skill_name: str,
    agent: str,
    home: Path | None = None,
    *,
    claude_config_dir: Path | None = None,
    codex_config_dir: Path | None = None,
) -> Path:
    """Install one skill for an agent, replacing only a changed bundle."""
    _validate_skill_name(skill_name)
    try:
        _SKILL_ROOTS[agent]
    except KeyError:
        raise ValueError(f"Unsupported skill agent: {agent!r}") from None
    source = _skills_source() / skill_name
    entrypoint = skill_entrypoint(source, agent)
    if not entrypoint.is_file():
        raise RuntimeError(f"Unity Gateway's `{skill_name}` skill resource is missing.")
    source_digest = _bundle_digest(source, entrypoint=entrypoint)
    if source_digest is None:
        raise RuntimeError(f"Unity Gateway's `{skill_name}` skill resource is invalid.")

    base = Path.home() if home is None else home
    claude_root = _claude_root(home, claude_config_dir)
    codex_root = codex_config_dir or (
        Path(os.environ["CODEX_HOME"])
        if home is None and os.environ.get("CODEX_HOME")
        else base / ".codex"
    )
    destination = (
        claude_root / "skills" if agent == AGENT_CLAUDE else codex_root / "skills"
    ) / skill_name
    if _bundle_digest(destination) != source_digest:
        _remove_skill_path(destination)
        shutil.copytree(source, destination)
        shutil.copy2(entrypoint, destination / "SKILL.md")
    if agent == AGENT_CLAUDE:
        _remove_legacy_claude_skill(skill_name, base, claude_root)
    _remove_alias(skill_name, agent, base, claude_root)
    return destination


def _owned_alias(alias: Path, agent: str, skill_name: str) -> bool:
    if alias.is_symlink() or not alias.is_file():
        return False
    try:
        text = alias.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return False
    return (
        (
            text.startswith(f"---\nug-owner: {skill_name}\n")
            or text == _claude_alias_text(skill_name, legacy=True)
        )
        if agent == AGENT_CLAUDE
        else text.endswith(_alias_marker(skill_name))
    )


def _remove_alias(skill_name: str, agent: str, base: Path, claude_root: Path) -> Path | None:
    if skill_name not in _ALIASED_SKILLS:
        return None
    alias = _alias_location(skill_name, agent, base, claude_root)
    if _owned_alias(alias, agent, skill_name):
        alias.unlink()
        if agent == AGENT_CODEX:
            with suppress(OSError):
                alias.parent.rmdir()
        return alias
    return None


def _remove_legacy_claude_skill(skill_name: str, base: Path, claude_root: Path) -> list[Path]:
    legacy = base / ".claude"
    if skill_name not in _ALIASED_SKILLS or legacy.resolve() == claude_root.resolve():
        return []
    removed = []
    destination = legacy / "skills" / skill_name
    if _remove_skill_path(destination):
        removed.append(destination)
    alias = _remove_alias(skill_name, AGENT_CLAUDE, base, legacy)
    if alias is not None:
        removed.append(alias)
    return removed


def uninstall_agent_skill(
    skill_name: str,
    agent: str,
    home: Path | None = None,
    *,
    claude_config_dir: Path | None = None,
    codex_config_dir: Path | None = None,
) -> bool:
    """Remove one skill from a single agent's directory, leaving other agents alone."""
    _validate_skill_name(skill_name)
    try:
        _SKILL_ROOTS[agent]
    except KeyError:
        raise ValueError(f"Unsupported skill agent: {agent!r}") from None

    base = Path.home() if home is None else home
    claude_root = _claude_root(home, claude_config_dir)
    codex_root = codex_config_dir or (
        Path(os.environ["CODEX_HOME"])
        if home is None and os.environ.get("CODEX_HOME")
        else base / ".codex"
    )
    destination = (
        claude_root / "skills" if agent == AGENT_CLAUDE else codex_root / "skills"
    ) / skill_name
    removed = _remove_skill_path(destination)
    removed = _remove_alias(skill_name, agent, base, claude_root) is not None or removed
    if agent == AGENT_CLAUDE:
        removed = bool(_remove_legacy_claude_skill(skill_name, base, claude_root)) or removed
    return removed


def uninstall_skill(
    skill_name: str,
    home: Path | None = None,
    *,
    claude_config_dir: Path | None = None,
    codex_config_dir: Path | None = None,
) -> list[Path]:
    """Remove one skill from current and legacy global skill directories."""
    _validate_skill_name(skill_name)

    base = Path.home() if home is None else home
    claude_root = _claude_root(home, claude_config_dir)
    codex_root = codex_config_dir or (
        Path(os.environ["CODEX_HOME"])
        if home is None and os.environ.get("CODEX_HOME")
        else base / ".codex"
    )
    roots = (
        claude_root / "skills",
        codex_root / "skills",
        *(base / root for root in _LEGACY_SKILL_ROOTS),
    )

    removed: list[Path] = []
    for root in roots:
        destination = root / skill_name
        if _remove_skill_path(destination):
            removed.append(destination)
    for agent in _SKILL_ROOTS:
        alias = _remove_alias(skill_name, agent, base, claude_root)
        if alias is not None:
            removed.append(alias)
    removed.extend(_remove_legacy_claude_skill(skill_name, base, claude_root))
    return removed
